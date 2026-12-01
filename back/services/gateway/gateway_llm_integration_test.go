package main

import (
	"context"
	"encoding/base64"
	"encoding/json"
	"net"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// stubLLM is an in-process aurora.llm.v1.LLMService. It records the requests
// the gateway sends so tests can assert on what actually crossed gRPC, and
// replays canned streams.
//
// The real adapter behind this service is covered by the aurora-llm tests;
// this stub isolates the gateway's own translation, framing and error mapping.
type stubLLM struct {
	llmv1.UnimplementedLLMServiceServer

	// chatResp is returned by Chat.
	chatResp *llmv1.ChatResponse
	// chatErr, when set, is returned by Chat.
	chatErr error
	// streamEvents are replayed by ChatStream, one per call.
	streamEvents []*llmv1.ChatStreamResponse
	// streamErr, when set, aborts ChatStream after the given number of events.
	streamErrAfter int
	streamErr      error
	// models is returned by ListModels.
	models []*llmv1.ModelInfo
	// showResp is returned by ShowModel.
	showResp *llmv1.ShowModelResponse
	// showErr, when set, is returned by ShowModel.
	showErr error
	// unloaded is returned by Unload.
	unloaded int32

	// Recorded requests.
	gotChat   *llmv1.ChatRequest
	gotStream *llmv1.ChatStreamRequest
	gotModels *llmv1.ListModelsRequest
	gotShow   *llmv1.ShowModelRequest
	gotUnload *llmv1.UnloadRequest
}

func (s *stubLLM) Chat(_ context.Context, req *llmv1.ChatRequest) (*llmv1.ChatResponse, error) {
	s.gotChat = req
	if s.chatErr != nil {
		return nil, s.chatErr
	}
	return s.chatResp, nil
}

func (s *stubLLM) ChatStream(req *llmv1.ChatStreamRequest, stream llmv1.LLMService_ChatStreamServer) error {
	s.gotStream = req
	// streamErrAfter bounds how many events are delivered before streamErr
	// aborts the call, which models a failure partway through a stream.
	limit := len(s.streamEvents)
	if s.streamErrAfter > 0 && s.streamErrAfter < limit {
		limit = s.streamErrAfter
	}
	for _, ev := range s.streamEvents[:limit] {
		if err := stream.Send(ev); err != nil {
			return err
		}
	}
	return s.streamErr
}

func (s *stubLLM) ListModels(_ context.Context, req *llmv1.ListModelsRequest) (*llmv1.ListModelsResponse, error) {
	s.gotModels = req
	return &llmv1.ListModelsResponse{Models: s.models}, nil
}

func (s *stubLLM) ShowModel(_ context.Context, req *llmv1.ShowModelRequest) (*llmv1.ShowModelResponse, error) {
	s.gotShow = req
	if s.showErr != nil {
		return nil, s.showErr
	}
	return s.showResp, nil
}

func (s *stubLLM) Unload(_ context.Context, req *llmv1.UnloadRequest) (*llmv1.UnloadResponse, error) {
	s.gotUnload = req
	return &llmv1.UnloadResponse{Unloaded: s.unloaded}, nil
}

// llmRig is the gateway wired to a stub LLM service over real gRPC.
type llmRig struct {
	gw   *Gateway
	stub *stubLLM
}

// startLLMRig boots a real gRPC server around the stub and points a gateway at
// it, so the tests traverse the actual transport.
func startLLMRig(t *testing.T, stub *stubLLM) *llmRig {
	t.Helper()

	lis, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	srv := grpc.NewServer()
	llmv1.RegisterLLMServiceServer(srv, stub)
	go func() { _ = srv.Serve(lis) }()

	cli, err := newClients(Config{LLMGRPCAddr: lis.Addr().String()})
	if err != nil {
		srv.Stop()
		t.Fatal(err)
	}
	t.Cleanup(srv.Stop)

	return &llmRig{
		gw:   &Gateway{cfg: Config{InternalToken: "test"}, cli: cli},
		stub: stub,
	}
}

// authed builds a request that has already passed auth.
func (rig *llmRig) authed(method, target string, body any) *http.Request {
	var r *http.Request
	if body == nil {
		r = httptest.NewRequest(method, target, nil)
	} else {
		raw, _ := json.Marshal(body)
		r = httptest.NewRequest(method, target, strings.NewReader(string(raw)))
	}
	return r.WithContext(withUser(r.Context(), "u1"))
}

// TestChatForwardsImageAndReasoning is the headline path: a caller posts an
// image and a reasoning request, and the gateway forwards both faithfully to
// the LLM service.
func TestChatForwardsImageAndReasoning(t *testing.T) {
	stub := &stubLLM{chatResp: &llmv1.ChatResponse{
		Content:  "A cat on a sofa.",
		Thinking: "The shape has pointy ears.",
		Model:    "llava",
		Usage: &llmv1.Usage{
			PromptTokens: 120, CompletionTokens: 9, TotalTokens: 129,
			TokensPerSecond: 3, DoneReason: "stop",
		},
	}}
	rig := startLLMRig(t, stub)

	// A real 1x1 PNG, base64-encoded, as a browser would send it.
	const pngB64 = "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="

	rec := httptest.NewRecorder()
	rig.gw.handleLLMChat(rec, rig.authed(http.MethodPost, "/api/v1/llm/chat", map[string]any{
		"model":          "llava",
		"reasoning":      "on",
		"reasoningLevel": "medium",
		"keepAlive":      "5m",
		"maxTokens":      256,
		"messages": []map[string]any{{
			"role":    "user",
			"content": "what is in this photo?",
			"images":  []string{"data:image/png;base64," + pngB64},
		}},
	}))

	if rec.Code != http.StatusOK {
		t.Fatalf("code = %d, body = %s", rec.Code, rec.Body.String())
	}

	// The response keeps reasoning separate from the answer.
	var got llmChatResponse
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil {
		t.Fatal(err)
	}
	if got.Thinking != "The shape has pointy ears." {
		t.Errorf("thinking = %q", got.Thinking)
	}
	if got.Content != "A cat on a sofa." {
		t.Errorf("content = %q", got.Content)
	}
	if got.Usage == nil || got.Usage.TotalTokens != 129 {
		t.Errorf("usage = %+v, want 129 total tokens", got.Usage)
	}

	// The request must have carried the decoded image bytes and the controls.
	if stub.gotChat == nil {
		t.Fatal("no request reached the LLM service")
	}
	msgs := stub.gotChat.GetMessages()
	if len(msgs) != 1 {
		t.Fatalf("expected 1 message, got %d", len(msgs))
	}
	imgs := msgs[0].GetImages()
	if len(imgs) != 1 {
		t.Fatalf("image not forwarded: %v", msgs[0])
	}
	decoded, err := base64.StdEncoding.DecodeString(pngB64)
	if err != nil {
		t.Fatal(err)
	}
	if string(imgs[0]) != string(decoded) {
		t.Error("the image did not survive the base64 decode")
	}

	cfg := stub.gotChat.GetModelConfig()
	if cfg.GetThinkingMode() != llmv1.ThinkingMode_THINKING_MODE_ENABLED {
		t.Errorf("thinking mode = %s, want ENABLED", cfg.GetThinkingMode())
	}
	if cfg.GetThinkingLevel() != "medium" {
		t.Errorf("thinking level = %q", cfg.GetThinkingLevel())
	}
	if cfg.GetKeepAlive() != "5m" {
		t.Errorf("keep alive = %q", cfg.GetKeepAlive())
	}
	if cfg.GetMaxTokens() != 256 {
		t.Errorf("max tokens = %d", cfg.GetMaxTokens())
	}
	if cfg.GetName() != "llava" {
		t.Errorf("model = %q", cfg.GetName())
	}
}

// TestChatForwardsToolDeclarations covers the agentic setup crossing gRPC.
func TestChatForwardsToolDeclarations(t *testing.T) {
	stub := &stubLLM{chatResp: &llmv1.ChatResponse{Content: "ok"}}
	rig := startLLMRig(t, stub)

	rec := httptest.NewRecorder()
	rig.gw.handleLLMChat(rec, rig.authed(http.MethodPost, "/api/v1/llm/chat", map[string]any{
		"model":    "qwen3:8b",
		"messages": []map[string]any{{"role": "user", "content": "weather?"}},
		"tools": []map[string]any{{
			"name":        "get_weather",
			"description": "Get the weather for a city",
			"parameters": map[string]any{
				"type":       "object",
				"properties": map[string]any{"city": map[string]any{"type": "string"}},
				"required":   []string{"city"},
			},
		}},
	}))
	if rec.Code != http.StatusOK {
		t.Fatalf("code = %d, body = %s", rec.Code, rec.Body.String())
	}

	tools := stub.gotChat.GetModelConfig().GetTools()
	if len(tools) != 1 {
		t.Fatalf("expected 1 tool, got %d", len(tools))
	}
	if tools[0].GetName() != "get_weather" {
		t.Errorf("tool name = %q", tools[0].GetName())
	}
	// The JSON schema must arrive as a serialized object, not a string.
	var schema map[string]any
	if err := json.Unmarshal([]byte(tools[0].GetParameters()), &schema); err != nil {
		t.Fatalf("tool parameters are not a JSON object: %v", err)
	}
	if schema["type"] != "object" {
		t.Errorf("schema type = %v, want object", schema["type"])
	}
}

// TestChatForwardsOptions covers the pass-through of raw model options.
func TestChatForwardsOptions(t *testing.T) {
	stub := &stubLLM{chatResp: &llmv1.ChatResponse{Content: "ok"}}
	rig := startLLMRig(t, stub)

	rec := httptest.NewRecorder()
	rig.gw.handleLLMChat(rec, rig.authed(http.MethodPost, "/api/v1/llm/chat", map[string]any{
		"model":    "m",
		"messages": []map[string]any{{"role": "user", "content": "hi"}},
		"options":  map[string]string{"num_ctx": "16384", "top_p": "0.9"},
	}))
	if rec.Code != http.StatusOK {
		t.Fatalf("code = %d, body = %s", rec.Code, rec.Body.String())
	}
	opts := stub.gotChat.GetModelConfig().GetOptions()
	if opts["num_ctx"] != "16384" || opts["top_p"] != "0.9" {
		t.Errorf("options = %v, want them forwarded verbatim", opts)
	}
}

// TestStreamEmitsSSEFrames covers the streaming surface: reasoning and content
// arrive on separate channels and a terminal event closes the stream.
func TestStreamEmitsSSEFrames(t *testing.T) {
	stub := &stubLLM{streamEvents: []*llmv1.ChatStreamResponse{
		{Model: "qwen3:8b", Thinking: "think"},
		{Model: "qwen3:8b", Content: "Hello"},
		{Model: "qwen3:8b", Content: " world"},
		{
			Model: "qwen3:8b", Done: true,
			ToolCalls: []*commonv1.ToolCall{{Name: "get_time", Arguments: `{}`}},
			Usage:     &llmv1.Usage{PromptTokens: 4, CompletionTokens: 2, TotalTokens: 6},
		},
	}}
	rig := startLLMRig(t, stub)

	rec := httptest.NewRecorder()
	rig.gw.handleLLMStream(rec, rig.authed(http.MethodPost, "/api/v1/llm/stream", map[string]any{
		"model":     "qwen3:8b",
		"reasoning": "on",
		"messages":  []map[string]any{{"role": "user", "content": "hi"}},
	}))
	if rec.Code != http.StatusOK {
		t.Fatalf("code = %d, body = %s", rec.Code, rec.Body.String())
	}

	events := readSSE(t, rec)
	var text, reasoning string
	var done *sseEvent
	for i := range events {
		switch events[i].Type {
		case "delta":
			text += events[i].Text
		case "reasoning":
			reasoning += events[i].Text
		case "done":
			done = &events[i]
		}
	}
	if text != "Hello world" {
		t.Errorf("streamed text = %q", text)
	}
	if reasoning != "think" {
		t.Errorf("reasoning = %q", reasoning)
	}
	if done == nil {
		t.Fatalf("no done event: %+v", events)
	}
	if done.Model != "qwen3:8b" {
		t.Errorf("done model = %q", done.Model)
	}
	if done.Usage == nil || done.Usage.TotalTokens != 6 {
		t.Errorf("done usage = %+v, want 6 tokens", done.Usage)
	}
	if len(done.ToolCalls) != 1 || done.ToolCalls[0].Name != "get_time" {
		t.Errorf("tool calls lost on the done event: %+v", done.ToolCalls)
	}
	// The final frame marks a clean finish, distinct from a truncated stream.
	if last := events[len(events)-1]; last.Type != "done" || !last.Done {
		t.Errorf("last frame = %+v, want a done marker", last)
	}
	// Streaming must actually be requested downstream.
	if stub.gotStream == nil {
		t.Error("no stream request reached the LLM service")
	}
}

// TestStreamSurfacesMidStreamError covers the awkward case: a failure after
// the response has started can no longer change the status code, so it must
// be delivered as an SSE error event.
func TestStreamSurfacesMidStreamError(t *testing.T) {
	stub := &stubLLM{
		streamEvents: []*llmv1.ChatStreamResponse{
			{Model: "m", Content: "partial"},
		},
		streamErrAfter: 1,
		streamErr:      status.Error(codes.Unavailable, "model runner crashed"),
	}
	rig := startLLMRig(t, stub)

	rec := httptest.NewRecorder()
	rig.gw.handleLLMStream(rec, rig.authed(http.MethodPost, "/api/v1/llm/stream", map[string]any{
		"model":    "m",
		"messages": []map[string]any{{"role": "user", "content": "hi"}},
	}))

	// The status is already committed, so it must remain 200.
	if rec.Code != http.StatusOK {
		t.Fatalf("code = %d, want 200 since the stream had started", rec.Code)
	}
	events := readSSE(t, rec)
	var sawErr bool
	for _, ev := range events {
		if ev.Type == "error" {
			sawErr = true
			if !strings.Contains(ev.Error, "model runner crashed") {
				t.Errorf("error text = %q, want the provider message", ev.Error)
			}
		}
	}
	if !sawErr {
		t.Errorf("no error event emitted: %+v", events)
	}
}

// TestStreamClientCancelStopsGeneration covers the resource-safety property:
// a client that disconnects must stop the downstream generation.
func TestStreamClientCancelStopsGeneration(t *testing.T) {
	// A stub that would emit forever if cancellation were not propagated.
	blocking := &blockingLLM{unblock: make(chan struct{}), cancelled: make(chan struct{})}
	t.Cleanup(func() { close(blocking.unblock) })

	lis, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		t.Fatal(err)
	}
	srv := grpc.NewServer()
	llmv1.RegisterLLMServiceServer(srv, blocking)
	go func() { _ = srv.Serve(lis) }()
	t.Cleanup(srv.Stop)

	cli, err := newClients(Config{LLMGRPCAddr: lis.Addr().String()})
	if err != nil {
		t.Fatal(err)
	}
	rig := &llmRig{gw: &Gateway{cfg: Config{InternalToken: "test"}, cli: cli}}

	// The cancellable context must be derived from the authed request so the
	// authenticated user survives: replacing the context outright would drop
	// it and the handler would reject the request before reaching the stream.
	base := rig.authed(http.MethodPost, "/api/v1/llm/stream", map[string]any{
		"model":    "m",
		"messages": []map[string]any{{"role": "user", "content": "hi"}},
	})
	ctx, cancel := context.WithCancel(base.Context())
	req := base.WithContext(ctx)

	done := make(chan struct{})
	go func() {
		defer close(done)
		rig.gw.handleLLMStream(httptest.NewRecorder(), req)
	}()

	time.Sleep(50 * time.Millisecond)
	cancel()

	select {
	case <-done:
	case <-time.After(5 * time.Second):
		t.Fatal("the handler did not return after the client cancelled")
	}
	// The service must have observed the cancellation too.
	select {
	case <-blocking.cancelled:
	case <-time.After(5 * time.Second):
		t.Fatal("the downstream stream was not cancelled")
	}
}

// blockingLLM streams indefinitely until its context is cancelled, recording
// that it observed the cancellation.
type blockingLLM struct {
	llmv1.UnimplementedLLMServiceServer
	unblock   chan struct{}
	cancelled chan struct{}
}

func (b *blockingLLM) ChatStream(_ *llmv1.ChatStreamRequest, stream llmv1.LLMService_ChatStreamServer) error {
	defer close(b.cancelled)
	for {
		select {
		case <-stream.Context().Done():
			return stream.Context().Err()
		case <-b.unblock:
			return nil
		default:
		}
		_ = stream.Send(&llmv1.ChatStreamResponse{Model: "m", Content: "x"})
		time.Sleep(5 * time.Millisecond)
	}
}

// TestListModelsCapabilityToggle covers the opt-in capability flag reaching
// the service, so the picker can choose between a fast and a detailed call.
func TestListModelsCapabilityToggle(t *testing.T) {
	stub := &stubLLM{models: []*llmv1.ModelInfo{
		{Provider: "ollama", Name: "llava:latest", Vision: true, Tools: true, CapabilitiesKnown: true},
		{Provider: "ollama", Name: "gemma3:4b", Thinking: true, CapabilitiesKnown: true},
	}}
	rig := startLLMRig(t, stub)

	t.Run("with capabilities", func(t *testing.T) {
		rec := httptest.NewRecorder()
		rig.gw.handleListModels(rec, rig.authed(http.MethodGet, "/api/v1/llm/models?capabilities=1", nil))
		if rec.Code != http.StatusOK {
			t.Fatalf("code = %d", rec.Code)
		}
		if !stub.gotModels.GetIncludeCapabilities() {
			t.Error("capabilities should have been requested")
		}

		var body struct {
			Models []map[string]any `json:"models"`
		}
		if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
			t.Fatal(err)
		}
		byName := map[string]map[string]any{}
		for _, m := range body.Models {
			byName[m["name"].(string)] = m
		}
		// A client can tell a vision model from a text-only one.
		if byName["llava:latest"]["vision"] != true {
			t.Errorf("llava should be a vision model: %v", byName["llava:latest"])
		}
		if byName["gemma3:4b"]["vision"] != false {
			t.Errorf("gemma3 should not be: %v", byName["gemma3:4b"])
		}
		if byName["gemma3:4b"]["thinking"] != true {
			t.Errorf("gemma3 should be a thinking model: %v", byName["gemma3:4b"])
		}
	})

	t.Run("without capabilities", func(t *testing.T) {
		stub.gotModels = nil
		rec := httptest.NewRecorder()
		rig.gw.handleListModels(rec, rig.authed(http.MethodGet, "/api/v1/llm/models", nil))
		if rec.Code != http.StatusOK {
			t.Fatalf("code = %d", rec.Code)
		}
		if stub.gotModels.GetIncludeCapabilities() {
			t.Error("capabilities should not have been requested by default")
		}
	})
}

// TestShowModelSurfacesCapabilities covers the single-model lookup and its
// 400 guard.
func TestShowModelSurfacesCapabilities(t *testing.T) {
	stub := &stubLLM{showResp: &llmv1.ShowModelResponse{
		Info: &llmv1.ModelInfo{
			Provider: "ollama", Name: "llava", Vision: true, Thinking: true,
			ContextLength: 8192, CapabilitiesKnown: true,
		},
		Capabilities:        []string{"completion", "vision", "thinking"},
		HasProjector:        true,
		LoadedContextLength: 4096,
		Loaded:              true,
	}}
	rig := startLLMRig(t, stub)

	rec := httptest.NewRecorder()
	rig.gw.handleLLMShowModel(rec, rig.authed(http.MethodGet, "/api/v1/llm/model?model=llava", nil))
	if rec.Code != http.StatusOK {
		t.Fatalf("code = %d, body = %s", rec.Code, rec.Body.String())
	}

	var body struct {
		Model struct {
			Vision        bool  `json:"vision"`
			Thinking      bool  `json:"thinking"`
			ContextLength int32 `json:"contextLength"`
		} `json:"model"`
		Capabilities  []string `json:"capabilities"`
		HasProjector  bool     `json:"hasProjector"`
		Loaded        bool     `json:"loaded"`
		LoadedContext int32    `json:"loadedContext"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if !body.Model.Vision || !body.Model.Thinking {
		t.Errorf("capability flags wrong: %+v", body.Model)
	}
	if body.Model.ContextLength != 8192 {
		t.Errorf("context length = %d, want 8192", body.Model.ContextLength)
	}
	if !body.HasProjector || !body.Loaded || body.LoadedContext != 4096 {
		t.Errorf("projector/loaded state wrong: %+v", body)
	}
	if len(body.Capabilities) != 3 {
		t.Errorf("raw capabilities = %v, want 3", body.Capabilities)
	}
	if stub.gotShow.GetName() != "llava" {
		t.Errorf("model name = %q", stub.gotShow.GetName())
	}

	t.Run("missing name is a 400", func(t *testing.T) {
		rec := httptest.NewRecorder()
		rig.gw.handleLLMShowModel(rec, rig.authed(http.MethodGet, "/api/v1/llm/model", nil))
		if rec.Code != http.StatusBadRequest {
			t.Errorf("code = %d, want 400", rec.Code)
		}
	})
}

// TestShowModelNotFoundMapsTo404 covers error classification reaching HTTP.
func TestShowModelNotFoundMapsTo404(t *testing.T) {
	stub := &stubLLM{showErr: status.Error(codes.NotFound, `model 'ghost' not found`)}
	rig := startLLMRig(t, stub)

	rec := httptest.NewRecorder()
	rig.gw.handleLLMShowModel(rec, rig.authed(http.MethodGet, "/api/v1/llm/model?model=ghost", nil))
	if rec.Code != http.StatusNotFound {
		t.Errorf("code = %d, want 404 (body: %s)", rec.Code, rec.Body.String())
	}
}

// TestChatVisionRejectionMapsTo400 covers the vision guard surfacing as a
// client error rather than a server error.
func TestChatVisionRejectionMapsTo400(t *testing.T) {
	stub := &stubLLM{chatErr: status.Error(codes.InvalidArgument,
		`image rejected (model_not_vision): model "gemma3:4b" does not accept image input`)}
	rig := startLLMRig(t, stub)

	rec := httptest.NewRecorder()
	rig.gw.handleLLMChat(rec, rig.authed(http.MethodPost, "/api/v1/llm/chat", map[string]any{
		"model":    "gemma3:4b",
		"messages": []map[string]any{{"role": "user", "content": "describe"}},
	}))
	if rec.Code != http.StatusBadRequest {
		t.Errorf("code = %d, want 400 (body: %s)", rec.Code, rec.Body.String())
	}
	if !strings.Contains(rec.Body.String(), "vision") {
		t.Errorf("the reason should reach the client: %s", rec.Body.String())
	}
}

// TestUnloadReleasesModels covers the VRAM-release route.
func TestUnloadReleasesModels(t *testing.T) {
	stub := &stubLLM{unloaded: 2}
	rig := startLLMRig(t, stub)

	rec := httptest.NewRecorder()
	rig.gw.handleLLMUnload(rec, rig.authed(http.MethodPost, "/api/v1/llm/unload", map[string]any{
		"models": []string{"gemma3:4b", "llava"},
	}))
	if rec.Code != http.StatusOK {
		t.Fatalf("code = %d, body = %s", rec.Code, rec.Body.String())
	}
	var body struct {
		Unloaded int `json:"unloaded"`
	}
	if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil {
		t.Fatal(err)
	}
	if body.Unloaded != 2 {
		t.Errorf("unloaded = %d, want 2", body.Unloaded)
	}
	if got := stub.gotUnload.GetModels(); len(got) != 2 {
		t.Errorf("models = %v, want both forwarded", got)
	}
}

// TestChatRejectsBadRequestBody covers the input validation guards.
func TestChatRejectsBadRequestBody(t *testing.T) {
	stub := &stubLLM{}
	rig := startLLMRig(t, stub)

	t.Run("no messages", func(t *testing.T) {
		rec := httptest.NewRecorder()
		rig.gw.handleLLMChat(rec, rig.authed(http.MethodPost, "/api/v1/llm/chat", map[string]any{
			"model": "m",
		}))
		if rec.Code != http.StatusBadRequest {
			t.Errorf("code = %d, want 400", rec.Code)
		}
	})

	t.Run("undecodable image", func(t *testing.T) {
		rec := httptest.NewRecorder()
		rig.gw.handleLLMChat(rec, rig.authed(http.MethodPost, "/api/v1/llm/chat", map[string]any{
			"model": "m",
			"messages": []map[string]any{{
				"role": "user", "content": "x", "images": []string{"!!!not-base64!!!"},
			}},
		}))
		if rec.Code != http.StatusBadRequest {
			t.Errorf("code = %d, want 400", rec.Code)
		}
	})

	t.Run("malformed json", func(t *testing.T) {
		req := httptest.NewRequest(http.MethodPost, "/", strings.NewReader("{not json"))
		req = req.WithContext(withUser(req.Context(), "u1"))
		rec := httptest.NewRecorder()
		rig.gw.handleLLMChat(rec, req)
		if rec.Code != http.StatusBadRequest {
			t.Errorf("code = %d, want 400", rec.Code)
		}
	})
}

// TestLargeImageIsForwardedIntact guards against truncation on a realistic
// attachment size.
func TestLargeImageIsForwardedIntact(t *testing.T) {
	stub := &stubLLM{chatResp: &llmv1.ChatResponse{Content: "ok"}}
	rig := startLLMRig(t, stub)

	raw := make([]byte, 2<<20) // 2 MiB
	for i := range raw {
		raw[i] = byte(i % 251)
	}
	// Prepend PNG magic so the payload is a plausible image.
	copy(raw, []byte("\x89PNG\r\n\x1a\n"))

	rec := httptest.NewRecorder()
	rig.gw.handleLLMChat(rec, rig.authed(http.MethodPost, "/api/v1/llm/chat", map[string]any{
		"model": "llava",
		"messages": []map[string]any{{
			"role": "user", "content": "describe",
			"images": []string{base64.StdEncoding.EncodeToString(raw)},
		}},
	}))
	if rec.Code != http.StatusOK {
		t.Fatalf("code = %d, body = %s", rec.Code, rec.Body.String())
	}

	got := stub.gotChat.GetMessages()[0].GetImages()[0]
	if len(got) != len(raw) {
		t.Fatalf("image size = %d, want %d", len(got), len(raw))
	}
	if string(got) != string(raw) {
		t.Error("a large image was corrupted in transit")
	}
}

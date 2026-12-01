package server

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"

	"github.com/mohammedaouamri5/aurora-llm/internal/llm"
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	api "github.com/ollama/ollama/api"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

// llmZeroOllama is an Ollama adapter with no usable client. It stands in where
// a test must not reach the provider at all.
type llmZeroOllama = llm.Ollama

// ollamaStub is a fake Ollama server. Each handler serves the path it is
// registered for, so a test can describe just the endpoints it exercises.
type ollamaStub struct {
	*httptest.Server
	// bodies records decoded request bodies per path.
	bodies map[string][]map[string]any
}

func newOllamaStub(t *testing.T, routes map[string]http.HandlerFunc) *ollamaStub {
	t.Helper()
	stub := &ollamaStub{bodies: map[string][]map[string]any{}}
	stub.Server = httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if h, ok := routes[r.URL.Path]; ok {
			// Read the body once, record it, then hand the handler a fresh
			// reader so it can decode the same payload again.
			raw, _ := io.ReadAll(r.Body)
			var body map[string]any
			_ = json.Unmarshal(raw, &body)
			stub.bodies[r.URL.Path] = append(stub.bodies[r.URL.Path], body)
			r.Body = io.NopCloser(bytes.NewReader(raw))
			h(w, r)
			return
		}
		http.NotFound(w, r)
	}))
	t.Cleanup(stub.Close)
	return stub
}

// ndjsonHandler replies with fixed NDJSON chunks, Ollama's streaming format.
func ndjsonHandler(chunks ...string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/x-ndjson")
		for _, c := range chunks {
			_, _ = w.Write([]byte(c + "\n"))
			if f, ok := w.(http.Flusher); ok {
				f.Flush()
			}
		}
	}
}

func jsonHandler(body string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(body))
	}
}

func (s *ollamaStub) service(t *testing.T) *Service {
	t.Helper()
	return NewService(ollamaAdapterFor(t, s.Server), llm.NewStudio(""))
}

func userTurns(contents ...string) []*commonv1.Message {
	out := make([]*commonv1.Message, len(contents))
	for i, c := range contents {
		out[i] = &commonv1.Message{Role: "user", Content: c}
	}
	return out
}

// TestChatStreamEmitsDeltasThenDone covers the streaming surface end to end:
// incremental content, a separate reasoning channel, and a terminal event
// carrying usage and the model name.
func TestChatStreamEmitsDeltasThenDone(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/chat": ndjsonHandler(
			`{"model":"qwen3:8b","message":{"role":"assistant","thinking":"considering"}}`,
			`{"model":"qwen3:8b","message":{"role":"assistant","content":"Hel"}}`,
			`{"model":"qwen3:8b","message":{"role":"assistant","content":"lo"}}`,
			`{"model":"qwen3:8b","message":{"role":"assistant","content":"!"},"done":true,`+
				`"done_reason":"stop","prompt_eval_count":10,"eval_count":5,"eval_duration":1000000000}`,
		),
	})
	s := stub.service(t)

	stream := &fakeStream{ctx: context.Background()}
	err := s.ChatStream(&llmv1.ChatStreamRequest{
		Messages:    userTurns("hi"),
		ModelConfig: &llmv1.ModelConfig{Name: "qwen3:8b"},
	}, stream)
	if err != nil {
		t.Fatalf("ChatStream: %v", err)
	}

	var content, thinking strings.Builder
	var last *llmv1.ChatStreamResponse
	for _, ev := range stream.events {
		content.WriteString(ev.GetContent())
		thinking.WriteString(ev.GetThinking())
		if ev.GetDone() {
			last = ev
		}
	}

	if content.String() != "Hello!" {
		t.Errorf("streamed content = %q, want Hello!", content.String())
	}
	if thinking.String() != "considering" {
		t.Errorf("streamed thinking = %q, want considering", thinking.String())
	}
	if last == nil {
		t.Fatal("no done event was emitted")
	}
	if last.GetModel() != "qwen3:8b" {
		t.Errorf("model = %q, want qwen3:8b", last.GetModel())
	}
	u := last.GetUsage()
	if u.GetPromptTokens() != 10 || u.GetCompletionTokens() != 5 {
		t.Errorf("usage = %d/%d, want 10/5", u.GetPromptTokens(), u.GetCompletionTokens())
	}
	if u.GetTotalTokens() != 15 {
		t.Errorf("total tokens = %d, want 15", u.GetTotalTokens())
	}
	if u.GetTokensPerSecond() < 4.9 || u.GetTokensPerSecond() > 5.1 {
		t.Errorf("tokens/sec = %v, want ~5", u.GetTokensPerSecond())
	}
	if u.GetDoneReason() != "stop" {
		t.Errorf("done reason = %q, want stop", u.GetDoneReason())
	}

	// Only the terminal event may carry usage, so a consumer can rely on it.
	for i, ev := range stream.events {
		if ev.GetDone() {
			continue
		}
		if ev.GetUsage() != nil {
			t.Errorf("event %d carries usage before done", i)
		}
	}
}

// TestChatStreamToolCallsOnTerminalEvent covers the agentic loop: the model
// asks for a tool, and the calls arrive with the done event.
func TestChatStreamToolCallsOnTerminalEvent(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/chat": ndjsonHandler(
			`{"model":"m","message":{"role":"assistant","content":"looking"},"done":false}`,
			`{"model":"m","message":{"role":"assistant","tool_calls":[{"function":{"name":"search",`+
				`"arguments":{"q":"aurora"}}}]},"done":true,"done_reason":"stop"}`,
		),
	})
	s := stub.service(t)

	stream := &fakeStream{ctx: context.Background()}
	err := s.ChatStream(&llmv1.ChatStreamRequest{
		Messages: userTurns("who is aurora?"),
		ModelConfig: &llmv1.ModelConfig{
			Name:  "m",
			Tools: []*llmv1.Tool{{Name: "search", Parameters: `{"type":"object"}`}},
		},
	}, stream)
	if err != nil {
		t.Fatalf("ChatStream: %v", err)
	}

	var calls []*commonv1.ToolCall
	for _, ev := range stream.events {
		if ev.GetDone() {
			calls = ev.GetToolCalls()
		}
	}
	if len(calls) != 1 {
		t.Fatalf("expected 1 tool call on the done event, got %d", len(calls))
	}
	if calls[0].GetName() != "search" {
		t.Errorf("tool name = %q, want search", calls[0].GetName())
	}
	var args map[string]any
	if err := json.Unmarshal([]byte(calls[0].GetArguments()), &args); err != nil {
		t.Fatalf("tool arguments are not JSON: %v", err)
	}
	if args["q"] != "aurora" {
		t.Errorf("tool arg q = %v, want aurora", args["q"])
	}

	// The tool declaration must have reached the provider.
	sent := stub.bodies["/api/chat"][0]
	if tools, ok := sent["tools"].([]any); !ok || len(tools) != 1 {
		t.Errorf("tool declaration not sent: %v", sent["tools"])
	}
}

// TestChatStreamFallsBackForNonStreamingProvider verifies a caller streaming
// against LM Studio still gets its answer as a single event.
func TestChatStreamFallsBackForNonStreamingProvider(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"choices":[{"index":0,"message":{"role":"assistant","content":"studio says hi"}}]}`))
	}))
	defer ts.Close()

	s := NewService(&llmZeroOllama{}, llm.NewStudio(ts.URL))
	stream := &fakeStream{ctx: context.Background()}
	err := s.ChatStream(&llmv1.ChatStreamRequest{
		Messages:    userTurns("hi"),
		ModelConfig: &llmv1.ModelConfig{Options: map[string]string{"provider": "studio"}},
	}, stream)
	if err != nil {
		t.Fatalf("ChatStream: %v", err)
	}

	if len(stream.events) != 1 {
		t.Fatalf("expected a single fallback event, got %d", len(stream.events))
	}
	ev := stream.events[0]
	if ev.GetContent() != "studio says hi" || !ev.GetDone() {
		t.Errorf("fallback event = %+v, want the full answer marked done", ev)
	}
}

// TestChatStreamRequiresMessages covers the request validation.
func TestChatStreamRequiresMessages(t *testing.T) {
	s := NewService(&llmZeroOllama{}, llm.NewStudio(""))
	err := s.ChatStream(&llmv1.ChatStreamRequest{}, &fakeStream{ctx: context.Background()})
	if status.Code(err) != codes.InvalidArgument {
		t.Errorf("code = %v, want InvalidArgument", status.Code(err))
	}
}

// TestChatSurfacesToolCallsAndUsage covers the unary surface returning the
// agentic and accounting fields alongside the text.
func TestChatSurfacesToolCallsAndUsage(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/chat": ndjsonHandler(
			`{"model":"m","message":{"role":"assistant","content":"done","tool_calls":[`+
				`{"function":{"name":"get_time","arguments":{}}}]},"done":true,"done_reason":"stop",`+
				`"prompt_eval_count":3,"eval_count":4}`,
		),
	})
	s := stub.service(t)

	resp, err := s.Chat(context.Background(), &llmv1.ChatRequest{
		Messages: userTurns("what time is it?"),
		ModelConfig: &llmv1.ModelConfig{
			Name:  "m",
			Tools: []*llmv1.Tool{{Name: "get_time"}},
		},
	})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}
	if len(resp.GetToolCalls()) != 1 {
		t.Errorf("expected the tool call to survive, got %d", len(resp.GetToolCalls()))
	}
	if !resp.GetDone() {
		t.Error("a unary response should always be marked done")
	}
	if resp.GetUsage().GetTotalTokens() != 7 {
		t.Errorf("total tokens = %d, want 7", resp.GetUsage().GetTotalTokens())
	}
	if resp.GetModel() != "m" {
		t.Errorf("model = %q, want m", resp.GetModel())
	}
}

// TestChatReturnsReasoningSeparately covers the reasoning channel: thinking
// text must arrive on its own field, not mixed into the answer.
func TestChatReturnsReasoningSeparately(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/chat": ndjsonHandler(
			`{"model":"m","message":{"role":"assistant","thinking":"I should ask for a tool",` +
				`"content":"Let me check."},"done":true}`,
		),
	})
	s := stub.service(t)

	resp, err := s.Chat(context.Background(), &llmv1.ChatRequest{
		Messages:    userTurns("weather?"),
		ModelConfig: &llmv1.ModelConfig{Name: "m", ThinkingMode: llmv1.ThinkingMode_THINKING_MODE_ENABLED},
	})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}
	if resp.GetThinking() != "I should ask for a tool" {
		t.Errorf("thinking = %q", resp.GetThinking())
	}
	if resp.GetContent() != "Let me check." {
		t.Errorf("content = %q, want the answer without the reasoning", resp.GetContent())
	}

	// The enabled control must have reached the provider.
	if think := stub.bodies["/api/chat"][0]["think"]; think != true {
		t.Errorf("think = %v, want true", think)
	}
}

// TestChatRejectsImageForTextModel covers the vision guard at the gRPC
// boundary: a caller gets InvalidArgument, not an opaque server error.
func TestChatRejectsImageForTextModel(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/show": jsonHandler(`{"capabilities":["completion"]}`),
	})
	s := stub.service(t)

	_, err := s.Chat(context.Background(), &llmv1.ChatRequest{
		Messages: []*commonv1.Message{{
			Role:    "user",
			Content: "describe this",
			Images:  [][]byte{[]byte("\x89PNG\r\n\x1a\n" + "data")},
		}},
		ModelConfig: &llmv1.ModelConfig{Name: "gemma3:4b"},
	})
	if status.Code(err) != codes.InvalidArgument {
		t.Errorf("code = %v, want InvalidArgument (err: %v)", status.Code(err), err)
	}
	if !strings.Contains(err.Error(), "vision") {
		t.Errorf("error should explain the vision limitation, got: %v", err)
	}
}

// TestChatAcceptsImageForVisionModel covers the happy path: a vision-capable
// model receives the image bytes.
func TestChatAcceptsImageForVisionModel(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/show": jsonHandler(`{"capabilities":["completion","vision"]}`),
		"/api/chat": ndjsonHandler(`{"model":"m","message":{"role":"assistant","content":"a cat"},"done":true}`),
	})
	s := stub.service(t)

	resp, err := s.Chat(context.Background(), &llmv1.ChatRequest{
		Messages: []*commonv1.Message{{
			Role:    "user",
			Content: "describe this",
			Images:  [][]byte{[]byte("\x89PNG\r\n\x1a\n" + "data")},
		}},
		ModelConfig: &llmv1.ModelConfig{Name: "llava"},
	})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}
	if resp.GetContent() != "a cat" {
		t.Errorf("content = %q", resp.GetContent())
	}

	imgs := stub.bodies["/api/chat"][0]["messages"].([]any)[0].(map[string]any)["images"].([]any)
	if len(imgs) != 1 {
		t.Fatalf("expected the image to be forwarded, got %d", len(imgs))
	}
}

// TestListModelsWithCapabilities covers opt-in capability detection: the
// picker can ask which models accept images instead of guessing from names.
func TestListModelsWithCapabilities(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/tags": jsonHandler(`{"models":[
			{"name":"llava:latest","size":4733363377,"details":{"family":"mllama","parameter_size":"7B","quantization_level":"Q4_0"}},
			{"name":"gemma3:4b","size":3216048384,"details":{"family":"gemma3","parameter_size":"4B","quantization_level":"Q4_0"}}
		]}`),
		// The stub keys off the model name in the request so each model
		// reports its own capabilities.
		"/api/show": func(w http.ResponseWriter, r *http.Request) {
			var body map[string]any
			_ = json.NewDecoder(r.Body).Decode(&body)
			if body["model"] == "llava:latest" {
				_, _ = w.Write([]byte(`{"capabilities":["completion","vision","tools"],` +
					`"model_info":{"mllama.context_length":4096}}`))
				return
			}
			_, _ = w.Write([]byte(`{"capabilities":["completion","thinking"]}`))
		},
	})
	s := stub.service(t)

	resp, err := s.ListModels(context.Background(), &llmv1.ListModelsRequest{IncludeCapabilities: true})
	if err != nil {
		t.Fatalf("ListModels: %v", err)
	}
	if len(resp.GetModels()) != 2 {
		t.Fatalf("expected 2 models, got %d", len(resp.GetModels()))
	}

	byName := map[string]*llmv1.ModelInfo{}
	for _, m := range resp.GetModels() {
		byName[m.GetName()] = m
	}

	llava := byName["llava:latest"]
	if llava == nil || !llava.GetVision() {
		t.Fatalf("llava should be reported as a vision model: %+v", llava)
	}
	if !llava.GetTools() {
		t.Error("llava should support tools")
	}
	if llava.GetThinking() {
		t.Error("llava should not be reported as a thinking model")
	}
	if llava.GetContextLength() != 4096 {
		t.Errorf("llava context length = %d, want 4096", llava.GetContextLength())
	}
	if llava.GetSizeBytes() == 0 || llava.GetFamily() != "mllama" {
		t.Errorf("llava metadata incomplete: %+v", llava)
	}

	gemma := byName["gemma3:4b"]
	if gemma == nil || gemma.GetVision() {
		t.Errorf("gemma3 should not be reported as a vision model: %+v", gemma)
	}
	if !gemma.GetThinking() {
		t.Error("gemma3 should be reported as a thinking model")
	}
	if !gemma.GetCapabilitiesKnown() {
		t.Error("capabilities were requested and should be marked known")
	}
}

// TestListModelsWithoutCapabilities covers the fast path: names only, no
// extra round trips.
func TestListModelsWithoutCapabilities(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/tags": jsonHandler(`{"models":[{"name":"gemma3:4b","details":{"parameter_size":"4B"}}]}`),
	})
	s := stub.service(t)

	resp, err := s.ListModels(context.Background(), &llmv1.ListModelsRequest{})
	if err != nil {
		t.Fatalf("ListModels: %v", err)
	}
	if len(resp.GetModels()) != 1 {
		t.Fatalf("expected 1 model, got %d", len(resp.GetModels()))
	}
	if resp.GetModels()[0].GetCapabilitiesKnown() {
		t.Error("capabilities should be unknown when not requested")
	}
	if len(stub.bodies["/api/show"]) != 0 {
		t.Error("capability detection should not run when not requested")
	}
}

// TestListModelsSurvivesDeadProvider covers resilience: an unreachable Ollama
// must not fail the whole call.
func TestListModelsSurvivesDeadProvider(t *testing.T) {
	s := NewService(
		llm.NewOllamaClient(api.NewClient(mustURL(t, "http://127.0.0.1:1"), http.DefaultClient)),
		llm.NewStudio(""),
	)
	resp, err := s.ListModels(context.Background(), &llmv1.ListModelsRequest{})
	if err != nil {
		t.Fatalf("ListModels should tolerate a dead provider: %v", err)
	}
	if len(resp.GetModels()) != 0 {
		t.Errorf("expected an empty list, got %d", len(resp.GetModels()))
	}
}

// TestShowModelReportsCapabilities covers the single-model capability lookup,
// including the live context window when the model is loaded.
func TestShowModelReportsCapabilities(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/show": jsonHandler(`{"capabilities":["completion","vision","thinking"],` +
			`"projector_info":{"clip":{}},"model_info":{"llama.context_length":8192}}`),
		"/api/ps":   jsonHandler(`{"models":[{"name":"llava","model":"llava","context_length":4096}]}`),
	})
	s := stub.service(t)

	resp, err := s.ShowModel(context.Background(), &llmv1.ShowModelRequest{Name: "llava"})
	if err != nil {
		t.Fatalf("ShowModel: %v", err)
	}
	if !resp.GetInfo().GetVision() || !resp.GetInfo().GetThinking() {
		t.Errorf("capabilities missing: %+v", resp.GetInfo())
	}
	if !resp.GetHasProjector() {
		t.Error("projector should be reported")
	}
	if len(resp.GetCapabilities()) != 3 {
		t.Errorf("raw capabilities = %v, want 3 entries", resp.GetCapabilities())
	}
	if !resp.GetLoaded() {
		t.Error("model should be reported as loaded")
	}
	// The live context window is more useful than the trained one.
	if resp.GetLoadedContextLength() != 4096 {
		t.Errorf("loaded context length = %d, want 4096", resp.GetLoadedContextLength())
	}
	if resp.GetInfo().GetContextLength() != 4096 {
		t.Errorf("info context length = %d, want the loaded 4096", resp.GetInfo().GetContextLength())
	}
}

// TestShowModelValidation covers argument checking and the provider guard.
func TestShowModelValidation(t *testing.T) {
	s := NewService(ollamaAdapterFor(t, newOllamaStub(t, nil).Server), llm.NewStudio(""))

	if _, err := s.ShowModel(context.Background(), &llmv1.ShowModelRequest{}); status.Code(err) != codes.InvalidArgument {
		t.Errorf("empty name: code = %v, want InvalidArgument", status.Code(err))
	}
	if _, err := s.ShowModel(context.Background(), &llmv1.ShowModelRequest{
		Name: "m", Provider: "studio",
	}); status.Code(err) != codes.Unimplemented {
		t.Errorf("studio provider: code = %v, want Unimplemented", status.Code(err))
	}
}

// TestShowModelMissingModelReturnsNotFound covers error classification: a
// missing model is NotFound, not a generic failure.
func TestShowModelMissingModelReturnsNotFound(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/show": func(w http.ResponseWriter, r *http.Request) {
			http.Error(w, `{"error":"model 'ghost' not found"}`, http.StatusNotFound)
		},
	})
	s := stub.service(t)

	_, err := s.ShowModel(context.Background(), &llmv1.ShowModelRequest{Name: "ghost"})
	if status.Code(err) != codes.NotFound {
		t.Errorf("code = %v, want NotFound (err: %v)", status.Code(err), err)
	}
}

// TestUnloadReleasesModels covers the VRAM-release RPC.
func TestUnloadReleasesModels(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/ps":       jsonHandler(`{"models":[{"name":"a"},{"name":"b"}]}`),
		"/api/generate": ndjsonHandler(`{"done":true}`),
	})
	s := stub.service(t)

	resp, err := s.Unload(context.Background(), &llmv1.UnloadRequest{Models: []string{"a"}})
	if err != nil {
		t.Fatalf("Unload: %v", err)
	}
	if resp.GetUnloaded() != 1 {
		t.Errorf("unloaded = %d, want 1", resp.GetUnloaded())
	}

	// With no names, everything resident is released.
	resp, err = s.Unload(context.Background(), &llmv1.UnloadRequest{})
	if err != nil {
		t.Fatalf("Unload all: %v", err)
	}
	if resp.GetUnloaded() != 2 {
		t.Errorf("unloaded = %d, want 2", resp.GetUnloaded())
	}
}

// TestUnloadWithNothingLoaded covers the no-op case.
func TestUnloadWithNothingLoaded(t *testing.T) {
	stub := newOllamaStub(t, map[string]http.HandlerFunc{
		"/api/ps": jsonHandler(`{"models":[]}`),
	})
	s := stub.service(t)

	resp, err := s.Unload(context.Background(), &llmv1.UnloadRequest{})
	if err != nil {
		t.Fatalf("Unload: %v", err)
	}
	if resp.GetUnloaded() != 0 {
		t.Errorf("unloaded = %d, want 0", resp.GetUnloaded())
	}
	if len(stub.bodies["/api/generate"]) != 0 {
		t.Error("no eviction request should be made when nothing is loaded")
	}
}

// TestChatDeadlineIsReportedAsDeadlineExceeded covers context handling: a
// cancelled caller gets the right code rather than a provider error.
func TestChatDeadlineIsReportedAsDeadlineExceeded(t *testing.T) {
	// A handler that blocks until the request context is cancelled, which
	// mimics a model that is taking too long.
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		<-r.Context().Done()
	}))
	defer ts.Close()

	s := NewService(ollamaAdapterFor(t, ts), llm.NewStudio(""))
	ctx, cancel := context.WithCancel(context.Background())
	go func() {
		cancel()
	}()

	_, err := s.Chat(ctx, &llmv1.ChatRequest{Messages: userTurns("hi")})
	code := status.Code(err)
	if code != codes.Canceled && code != codes.DeadlineExceeded {
		t.Errorf("code = %v, want Canceled or DeadlineExceeded (err: %v)", code, err)
	}
}

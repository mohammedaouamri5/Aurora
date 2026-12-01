package main

import (
	"bufio"
	"context"
	"encoding/base64"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// sseEvent is one decoded server-sent event from the streaming endpoint. It
// mirrors llmStreamEvent so a change to the wire shape fails the test.
type sseEvent struct {
	Type      string     `json:"type"`
	Text      string     `json:"text"`
	Done      bool       `json:"done"`
	Error     string     `json:"error"`
	Model     string     `json:"model"`
	ToolCalls []ToolCall `json:"tool_calls"`
	Usage     *struct {
		TotalTokens     int     `json:"totalTokens"`
		TokensPerSecond float64 `json:"tokensPerSecond"`
	} `json:"usage"`
}

// postJSON sends a body to a handler and returns the recorder.
func postJSON(t *testing.T, h http.HandlerFunc, body any) *httptest.ResponseRecorder {
	t.Helper()
	raw, err := json.Marshal(body)
	if err != nil {
		t.Fatal(err)
	}
	req := httptest.NewRequest(http.MethodPost, "/", strings.NewReader(string(raw)))
	// A populated user context stands in for a successful auth middleware.
	req = req.WithContext(withUser(req.Context(), "u1"))
	rec := httptest.NewRecorder()
	h(rec, req)
	return rec
}

// readSSE decodes the event stream from a recording response.
func readSSE(t *testing.T, rec *httptest.ResponseRecorder) []sseEvent {
	t.Helper()
	if ct := rec.Header().Get("Content-Type"); !strings.HasPrefix(ct, "text/event-stream") {
		t.Fatalf("Content-Type = %q, want text/event-stream", ct)
	}
	var events []sseEvent
	sc := bufio.NewScanner(strings.NewReader(rec.Body.String()))
	for sc.Scan() {
		line := sc.Text()
		if !strings.HasPrefix(line, "data: ") {
			continue
		}
		var ev sseEvent
		if err := json.Unmarshal([]byte(strings.TrimPrefix(line, "data: ")), &ev); err != nil {
			t.Fatalf("bad SSE payload %q: %v", line, err)
		}
		events = append(events, ev)
	}
	return events
}

// ---- pure conversion helpers ----------------------------------------------

// TestThinkingModeFromString covers the JSON reasoning field mapping,
// including the tolerant handling of legacy spellings.
func TestThinkingModeFromString(t *testing.T) {
	cases := map[string]string{
		"on": "THINKING_MODE_ENABLED", "true": "THINKING_MODE_ENABLED",
		"enabled": "THINKING_MODE_ENABLED", "ON": "THINKING_MODE_ENABLED",
		"off": "THINKING_MODE_DISABLED", "false": "THINKING_MODE_DISABLED",
		"disabled": "THINKING_MODE_DISABLED",
		"auto":     "THINKING_MODE_AUTO", "": "THINKING_MODE_AUTO",
		// An unknown value must not be rejected, so an older client still works.
		"nonsense": "THINKING_MODE_AUTO", "maybe": "THINKING_MODE_AUTO",
	}
	for in, want := range cases {
		got := thinkingModeFromString(in).String()
		if got != want {
			t.Errorf("thinkingModeFromString(%q) = %s, want %s", in, got, want)
		}
	}
}

// TestDecodeImagePayload covers the two encodings a browser may send: a data
// URL and a bare base64 string.
func TestDecodeImagePayload(t *testing.T) {
	raw := []byte("\x89PNG\r\n\x1a\nfake image data")
	b64 := base64.StdEncoding.EncodeToString(raw)

	t.Run("bare base64", func(t *testing.T) {
		got, err := decodeImagePayload(b64)
		if err != nil {
			t.Fatalf("decode: %v", err)
		}
		if string(got) != string(raw) {
			t.Errorf("round trip = %q, want %q", got, raw)
		}
	})

	t.Run("data url", func(t *testing.T) {
		got, err := decodeImagePayload("data:image/png;base64," + b64)
		if err != nil {
			t.Fatalf("decode: %v", err)
		}
		if string(got) != string(raw) {
			t.Errorf("round trip = %q, want %q", got, raw)
		}
	})

	t.Run("data url with other mime", func(t *testing.T) {
		got, err := decodeImagePayload("data:image/jpeg;base64," + b64)
		if err != nil {
			t.Fatalf("decode: %v", err)
		}
		if string(got) != string(raw) {
			t.Error("mime type in the prefix should be ignored")
		}
	})

	t.Run("unpadded base64", func(t *testing.T) {
		got, err := decodeImagePayload(base64.RawStdEncoding.EncodeToString(raw))
		if err != nil {
			t.Fatalf("decode: %v", err)
		}
		if string(got) != string(raw) {
			t.Error("unpadded base64 should decode")
		}
	})

	t.Run("rejects bad input", func(t *testing.T) {
		for _, in := range []string{"", "   ", "data:image/png;base64", "not base64!!!"} {
			if _, err := decodeImagePayload(in); err == nil {
				t.Errorf("expected an error for %q", in)
			}
		}
	})
}

// TestRequestToProto covers the JSON request conversion, including tool
// declarations and option pass-through.
func TestRequestToProto(t *testing.T) {
	temp := float32(0)
	req := &llmChatRequest{
		Messages:       []*chatMessage{{Role: "user", Content: "hi"}},
		Model:          "qwen3:8b",
		Reasoning:      "on",
		ReasoningLevel: "high",
		KeepAlive:      "5m",
		Temperature:    &temp,
		MaxTokens:      256,
		Options:        map[string]string{"num_ctx": "8192"},
		Tools: []llmTool{
			{Name: "search", Description: "Search the web", Parameters: json.RawMessage(`{"type":"object"}`)},
			{Name: "  "}, // blank name must be dropped
		},
	}

	cfg := req.toProto()
	if cfg.GetName() != "qwen3:8b" {
		t.Errorf("name = %q", cfg.GetName())
	}
	if cfg.GetThinkingMode() != 1 && cfg.GetThinkingMode().String() != "THINKING_MODE_ENABLED" {
		t.Errorf("thinking mode = %s, want ENABLED", cfg.GetThinkingMode())
	}
	if cfg.GetThinkingLevel() != "high" {
		t.Errorf("thinking level = %q", cfg.GetThinkingLevel())
	}
	if cfg.GetKeepAlive() != "5m" {
		t.Errorf("keep alive = %q", cfg.GetKeepAlive())
	}
	// An explicit zero temperature must survive, which is why the JSON field
	// is a pointer.
	if cfg.GetTemperature() != 0 {
		t.Errorf("temperature = %v, want 0", cfg.GetTemperature())
	}
	if cfg.GetMaxTokens() != 256 {
		t.Errorf("max tokens = %d", cfg.GetMaxTokens())
	}
	if cfg.GetOptions()["num_ctx"] != "8192" {
		t.Errorf("options = %v", cfg.GetOptions())
	}
	if len(cfg.GetTools()) != 1 {
		t.Fatalf("expected the blank-named tool to be dropped, got %d", len(cfg.GetTools()))
	}
	if cfg.GetTools()[0].GetName() != "search" {
		t.Errorf("tool name = %q", cfg.GetTools()[0].GetName())
	}
	if cfg.GetTools()[0].GetParameters() != `{"type":"object"}` {
		t.Errorf("tool parameters = %q", cfg.GetTools()[0].GetParameters())
	}
}

// TestParseMessages covers message conversion, including image decoding and
// tool call history.
func TestParseMessages(t *testing.T) {
	png := base64.StdEncoding.EncodeToString([]byte("\x89PNG\r\n\x1a\ndata"))
	req := &llmChatRequest{Messages: []*chatMessage{
		{Role: "user", Content: "what is this?", Images: []string{"data:image/png;base64," + png}},
		{Role: "assistant", ToolCalls: []ToolCall{{Name: "search", Arguments: `{"q":"x"}`}}},
		{Role: "tool", ToolName: "search", Content: "result"},
	}}

	msgs, err := req.parseMessages()
	if err != nil {
		t.Fatalf("parseMessages: %v", err)
	}
	if len(msgs) != 3 {
		t.Fatalf("expected 3 messages, got %d", len(msgs))
	}
	if len(msgs[0].GetImages()) != 1 {
		t.Fatalf("image not decoded: %v", msgs[0].GetImages())
	}
	if !strings.HasPrefix(string(msgs[0].GetImages()[0]), "\x89PNG") {
		t.Errorf("decoded image = %q, want the PNG magic bytes", msgs[0].GetImages()[0])
	}
	if len(msgs[1].GetToolCalls()) != 1 || msgs[1].GetToolCalls()[0].GetName() != "search" {
		t.Errorf("tool call history lost: %v", msgs[1].GetToolCalls())
	}
	if msgs[2].GetToolName() != "search" {
		t.Errorf("tool name = %q", msgs[2].GetToolName())
	}
}

func TestParseMessagesRequiresMessages(t *testing.T) {
	if _, err := (&llmChatRequest{}).parseMessages(); err == nil {
		t.Error("expected an error for an empty message list")
	}
}

func TestParseMessagesRejectsBadImage(t *testing.T) {
	req := &llmChatRequest{Messages: []*chatMessage{
		{Role: "user", Content: "x", Images: []string{"!!!not base64!!!"}},
	}}
	_, err := req.parseMessages()
	if err == nil {
		t.Fatal("expected an error for an undecodable image")
	}
	// The message index must be reported so a client can point at the culprit.
	if !strings.Contains(err.Error(), "message 0 image 0") {
		t.Errorf("error should locate the bad image, got: %v", err)
	}
}

// TestUsageToJSON covers the accounting conversion.
func TestUsageToJSON(t *testing.T) {
	if usageToJSON(nil) != nil {
		t.Error("a nil usage should stay nil")
	}
	got := usageToJSON(protoUsage(12, 8, 4.5, "stop"))
	if got.PromptTokens != 12 || got.CompletionTokens != 8 || got.TotalTokens != 20 {
		t.Errorf("tokens = %+v", got)
	}
	if got.TokensPerSecond != 4.5 {
		t.Errorf("rate = %v, want 4.5", got.TokensPerSecond)
	}
	if got.DoneReason != "stop" {
		t.Errorf("done reason = %q", got.DoneReason)
	}
}

// TestModelInfoToJSON covers the capability flags reaching the JSON API, so a
// client can tell a vision model from a text one without guessing.
func TestModelInfoToJSON(t *testing.T) {
	got := modelInfoToJSON(protoModelInfo("llava:latest", true, false, true, 4096))
	if got["vision"] != true {
		t.Error("vision flag lost")
	}
	if got["thinking"] != true {
		t.Error("thinking flag lost")
	}
	if got["tools"] != false {
		t.Error("tools flag should be false")
	}
	if got["contextLength"] != int32(4096) {
		t.Errorf("context length = %v, want 4096", got["contextLength"])
	}
	if got["name"] != "llava:latest" {
		t.Errorf("name = %v", got["name"])
	}
	if got["capabilitiesKnown"] != true {
		t.Error("capabilitiesKnown lost")
	}
	if modelInfoToJSON(nil) != nil {
		t.Error("a nil ModelInfo should map to nil")
	}
}

// TestUnauthorizedIsRejected covers the auth guard on the new routes.
func TestUnauthorizedIsRejected(t *testing.T) {
	gw := &Gateway{}
	for name, h := range map[string]http.HandlerFunc{
		"chat":   gw.handleLLMChat,
		"stream": gw.handleLLMStream,
		"show":   gw.handleLLMShowModel,
		"unload": gw.handleLLMUnload,
	} {
		req := httptest.NewRequest(http.MethodPost, "/", strings.NewReader("{}"))
		rec := httptest.NewRecorder()
		h(rec, req)
		if rec.Code != http.StatusUnauthorized {
			t.Errorf("%s: code = %d, want 401", name, rec.Code)
		}
	}
}

// TestRequestTimeoutSkipsLLMRoutes covers the middleware exception: the LLM
// generation routes must not be cut off by the 30s budget, while everything
// else still is.
func TestRequestTimeoutSkipsLLMRoutes(t *testing.T) {
	gw := &Gateway{}
	var sawDeadline string
	h := gw.requestTimeout(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if _, ok := r.Context().Deadline(); ok {
			sawDeadline = "yes"
		} else {
			sawDeadline = "no"
		}
	}))

	for _, path := range []string{"/api/v1/llm/chat", "/api/v1/llm/stream", "/api/v1/llm/unload"} {
		sawDeadline = ""
		h.ServeHTTP(httptest.NewRecorder(), httptest.NewRequest(http.MethodPost, path, nil))
		if sawDeadline != "no" {
			t.Errorf("%s should have no deadline, got deadline: %s", path, sawDeadline)
		}
	}

	for _, path := range []string{"/api/v1/llm/models", "/api/v1/tts/synthesize", "/ws"} {
		sawDeadline = ""
		h.ServeHTTP(httptest.NewRecorder(), httptest.NewRequest(http.MethodGet, path, nil))
		if sawDeadline != "yes" {
			t.Errorf("%s should keep a deadline, got: %s", path, sawDeadline)
		}
	}
}

// withUser attaches an authenticated user to a context.
func withUser(ctx context.Context, id string) context.Context {
	return context.WithValue(ctx, ctxUserID, id)
}

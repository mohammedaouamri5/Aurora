package llm

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"net/url"
	"strings"
	"testing"

	"github.com/mohammedaouamri5/aurora-llm/internal/model"
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	api "github.com/ollama/ollama/api"
)

// fakeOllama is a stub of the subset of the Ollama HTTP API the adapter uses.
// Requests are captured so tests can assert on the wire format.
type fakeOllama struct {
	// requests records the decoded body of every call, keyed by path.
	requests map[string][]map[string]any
	// handlers produce a response body for a path.
	handlers map[string]func(w http.ResponseWriter, r *http.Request)
}

func newFakeOllama() *fakeOllama {
	return &fakeOllama{
		requests: map[string][]map[string]any{},
		handlers: map[string]func(w http.ResponseWriter, r *http.Request){},
	}
}

func (f *fakeOllama) handle(path string, fn func(w http.ResponseWriter, r *http.Request)) *fakeOllama {
	f.handlers[path] = fn
	return f
}

// ndjson replies with pre-canned NDJSON chunks, which is how Ollama frames a
// streamed response.
func (f *fakeOllama) ndjson(path string, chunks ...string) *fakeOllama {
	return f.handle(path, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/x-ndjson")
		for _, c := range chunks {
			_, _ = w.Write([]byte(c + "\n"))
			if f, ok := w.(http.Flusher); ok {
				f.Flush()
			}
		}
	})
}

// jsonBody replies with a single JSON object.
func (f *fakeOllama) jsonBody(path string, body string) *fakeOllama {
	return f.handle(path, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(body))
	})
}

func (f *fakeOllama) start(t *testing.T) *Ollama {
	t.Helper()
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if h, ok := f.handlers[r.URL.Path]; ok {
			var body map[string]any
			_ = json.NewDecoder(r.Body).Decode(&body)
			f.requests[r.URL.Path] = append(f.requests[r.URL.Path], body)
			h(w, r)
			return
		}
		http.NotFound(w, r)
	}))
	t.Cleanup(ts.Close)

	u, err := url.Parse(ts.URL)
	if err != nil {
		t.Fatal(err)
	}
	return NewOllamaClient(api.NewClient(u, ts.Client()))
}

// last returns the most recent request body sent to path.
func (f *fakeOllama) last(t *testing.T, path string) map[string]any {
	t.Helper()
	reqs := f.requests[path]
	if len(reqs) == 0 {
		t.Fatalf("no request recorded for %s", path)
	}
	return reqs[len(reqs)-1]
}

const okChat = `{"model":"m","message":{"role":"assistant","content":"hello"},"done":true}`

// TestOptionsArePlumbed is the regression test for the dropped options map:
// everything in ModelConfig.options must reach Ollama with a JSON type that
// matches the field, not as a bare string.
func TestOptionsArePlumbed(t *testing.T) {
	f := newFakeOllama().ndjson("/api/chat", okChat)
	o := f.start(t)

	cfg := model.Config{
		Name:     "gemma4:12b",
		Provider: model.ProviderOllama,
		Options: map[string]string{
			"num_ctx":        "8192",
			"num_predict":    "256",
			"top_p":          "0.9",
			"repeat_penalty": "1.1",
			"num_thread":     "8",
			"seed":           "42",
			"stop":           "\n\nUser:",
			"mirostat":       "0",
		},
	}

	if _, err := o.Chat(context.Background(), userTurn("hi"), cfg); err != nil {
		t.Fatalf("Chat: %v", err)
	}

	opts, ok := f.last(t, "/api/chat")["options"].(map[string]any)
	if !ok {
		t.Fatalf("options missing from request: %v", f.last(t, "/api/chat"))
	}

	// Integer options must be JSON numbers, not strings.
	for key, want := range map[string]float64{
		"num_ctx":     8192,
		"num_predict": 256,
		"top_p":       0.9,
		"num_thread":  8,
		"seed":        42,
		"mirostat":    0,
	} {
		got, ok := opts[key].(float64)
		if !ok {
			t.Errorf("option %q = %#v, want a JSON number", key, opts[key])
			continue
		}
		if got != want {
			t.Errorf("option %q = %v, want %v", key, got, want)
		}
	}

	// A free-form option stays a string.
	if got, ok := opts["stop"].(string); !ok || got != "\n\nUser:" {
		t.Errorf("stop = %#v, want the string %q", opts["stop"], "\n\nUser:")
	}

	// The provider routing hint is gateway bookkeeping, not a model option.
	if _, present := opts["provider"]; present {
		t.Error("provider hint leaked into model options")
	}
}

// TestMaxTokensFillsNumPredict covers the scalar fields filling option gaps
// without overriding an explicitly pinned option.
func TestMaxTokensFillsNumPredict(t *testing.T) {
	f := newFakeOllama().ndjson("/api/chat", okChat)
	o := f.start(t)

	// MaxTokens set, no num_predict in options: MaxTokens should win.
	_, err := o.Chat(context.Background(), userTurn("hi"), model.Config{
		Name: "m", MaxTokens: 128, Temperature: 0.5,
	})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}
	opts := f.last(t, "/api/chat")["options"].(map[string]any)
	if got := opts["num_predict"]; got != float64(128) {
		t.Errorf("num_predict = %v, want 128", got)
	}
	if got := opts["temperature"]; got != 0.5 {
		t.Errorf("temperature = %v, want 0.5", got)
	}

	// num_predict explicitly set: it must not be overwritten by MaxTokens.
	_, err = o.Chat(context.Background(), userTurn("hi"), model.Config{
		Name: "m", MaxTokens: 128,
		Options: map[string]string{"num_predict": "7"},
	})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}
	opts = f.last(t, "/api/chat")["options"].(map[string]any)
	if got := opts["num_predict"]; got != float64(7) {
		t.Errorf("num_predict = %v, want the pinned 7", got)
	}
}

// TestThinkingTriState covers the three reasoning controls: auto sends no
// think field, on sends true, off sends an explicit false.
func TestThinkingTriState(t *testing.T) {
	cases := []struct {
		name    string
		cfg     model.Config
		wantSet bool
		want    any
	}{
		{"auto leaves default alone", model.Config{Name: "m", ThinkingMode: model.ThinkingAuto}, false, nil},
		{"on forces reasoning", model.Config{Name: "m", ThinkingMode: model.ThinkingOn}, true, true},
		{"off suppresses reasoning", model.Config{Name: "m", ThinkingMode: model.ThinkingOff}, true, false},
		{"level sets graded thinking", model.Config{Name: "m", ThinkingMode: model.ThinkingOn, ThinkingLevel: "high"}, true, "high"},
		{"legacy bool enables thinking", model.Config{Name: "m", Thinking: true}, true, true},
	}

	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			f := newFakeOllama().ndjson("/api/chat", okChat)
			o := f.start(t)
			if _, err := o.Chat(context.Background(), userTurn("hi"), c.cfg); err != nil {
				t.Fatalf("Chat: %v", err)
			}
			body := f.last(t, "/api/chat")
			think, present := body["think"]
			if present != c.wantSet {
				t.Fatalf("think present = %v, want %v (body: %v)", present, c.wantSet, body)
			}
			if c.wantSet && think != c.want {
				t.Errorf("think = %#v, want %#v", think, c.want)
			}
		})
	}
}

// TestThinkingIsCollected verifies the reasoning text from a streamed reply
// is reassembled, and kept separate from the answer.
func TestThinkingIsCollected(t *testing.T) {
	f := newFakeOllama().ndjson("/api/chat",
		`{"message":{"role":"assistant","thinking":"step 1 "}}`,
		`{"message":{"role":"assistant","thinking":"step 2"}}`,
		`{"message":{"role":"assistant","content":"the answer"},"done":true}`,
	)
	o := f.start(t)

	res, err := o.Chat(context.Background(), userTurn("hi"), model.Config{Name: "m"})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}
	if res.Thinking != "step 1 step 2" {
		t.Errorf("thinking = %q, want the reassembled reasoning", res.Thinking)
	}
	if res.Content != "the answer" {
		t.Errorf("content = %q, want the answer only", res.Content)
	}
}

// TestUsageAndToolCalls covers the metrics translation and the tool call
// round trip: arguments arrive as a decoded map and must be re-encoded.
func TestUsageAndToolCalls(t *testing.T) {
	f := newFakeOllama().ndjson("/api/chat",
		`{"message":{"role":"assistant","content":"looking it up","tool_calls":[`+
			`{"function":{"name":"search","arguments":{"q":"weather","limit":5}}}]},`+
			`"done":true,"done_reason":"stop",`+
			`"prompt_eval_count":12,"eval_count":8,`+
			`"eval_duration":2000000000,"load_duration":500000000,`+
			`"total_duration":3000000000}`,
	)
	o := f.start(t)

	res, err := o.Chat(context.Background(), userTurn("hi"), model.Config{Name: "m"})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}

	if len(res.ToolCalls) != 1 {
		t.Fatalf("expected 1 tool call, got %d", len(res.ToolCalls))
	}
	tc := res.ToolCalls[0]
	if tc.GetName() != "search" {
		t.Errorf("tool name = %q, want search", tc.GetName())
	}
	// The arguments must be valid JSON that round-trips the decoded map.
	var args map[string]any
	if err := json.Unmarshal([]byte(tc.GetArguments()), &args); err != nil {
		t.Fatalf("tool arguments are not valid JSON: %v", err)
	}
	if args["q"] != "weather" {
		t.Errorf("tool arg q = %v, want weather", args["q"])
	}

	u := res.Usage
	if u.PromptTokens != 12 || u.CompletionTokens != 8 || u.TotalTokens != 20 {
		t.Errorf("token counts = %d/%d/%d, want 12/8/20", u.PromptTokens, u.CompletionTokens, u.TotalTokens)
	}
	// 8 tokens over 2s is 4 tokens/sec.
	if u.TokensPerSecond < 3.9 || u.TokensPerSecond > 4.1 {
		t.Errorf("tokens/sec = %v, want ~4", u.TokensPerSecond)
	}
	if u.DoneReason != "stop" {
		t.Errorf("done reason = %q, want stop", u.DoneReason)
	}
}

// TestToolDeclarationsAreSent covers advertising tool schemas to the model.
func TestToolDeclarationsAreSent(t *testing.T) {
	f := newFakeOllama().ndjson("/api/chat", okChat)
	o := f.start(t)

	_, err := o.Chat(context.Background(), userTurn("hi"), model.Config{
		Name: "m",
		Tools: []model.Tool{{
			Name:        "get_weather",
			Description: "Get the weather for a city",
			Parameters: `{"type":"object","properties":{"city":{"type":"string","description":"City name"}},"required":["city"]}`,
		}},
	})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}

	tools, ok := f.last(t, "/api/chat")["tools"].([]any)
	if !ok || len(tools) != 1 {
		t.Fatalf("tools not sent: %v", f.last(t, "/api/chat"))
	}
	fn := tools[0].(map[string]any)["function"].(map[string]any)
	if fn["name"] != "get_weather" {
		t.Errorf("tool name = %v, want get_weather", fn["name"])
	}
	params := fn["parameters"].(map[string]any)
	if params["type"] != "object" {
		t.Errorf("parameters.type = %v, want object", params["type"])
	}
	props := params["properties"].(map[string]any)
	if _, ok := props["city"]; !ok {
		t.Errorf("city property missing: %v", props)
	}
}

// TestToolCallsReplayInHistory covers sending prior tool calls back to the
// model as conversation history.
func TestToolCallsReplayInHistory(t *testing.T) {
	f := newFakeOllama().ndjson("/api/chat", okChat)
	o := f.start(t)

	msgs := []*commonv1.Message{
		{Role: "user", Content: "weather?"},
		{Role: "assistant", ToolCalls: []*commonv1.ToolCall{
			{Name: "get_weather", Arguments: `{"city":"Paris"}`},
		}},
		{Role: "tool", ToolName: "get_weather", Content: "18C sunny"},
	}
	if _, err := o.Chat(context.Background(), msgs, model.Config{Name: "m"}); err != nil {
		t.Fatalf("Chat: %v", err)
	}

	sent := f.last(t, "/api/chat")["messages"].([]any)
	if len(sent) != 3 {
		t.Fatalf("expected 3 messages, got %d", len(sent))
	}
	assistant := sent[1].(map[string]any)
	calls := assistant["tool_calls"].([]any)
	fn := calls[0].(map[string]any)["function"].(map[string]any)
	if fn["name"] != "get_weather" {
		t.Errorf("replayed tool name = %v", fn["name"])
	}
	if args := fn["arguments"].(map[string]any); args["city"] != "Paris" {
		t.Errorf("replayed arguments = %v, want city=Paris", args)
	}
	toolMsg := sent[2].(map[string]any)
	if toolMsg["role"] != "tool" || toolMsg["tool_name"] != "get_weather" {
		t.Errorf("tool result message mapped wrong: %v", toolMsg)
	}
}

// TestVisionImagesAreSent covers the happy path for a visual model: the
// image bytes must reach Ollama base64-encoded.
func TestVisionImagesAreSent(t *testing.T) {
	png := []byte("\x89PNG\r\n\x1a\n" + strings.Repeat("x", 32))

	f := newFakeOllama().handle("/api/show",
		jsonShower(`{"capabilities":["completion","vision","tools"]}`)).
		ndjson("/api/chat", okChat)
	o := f.start(t)

	_, err := o.Chat(context.Background(), []*commonv1.Message{
		{Role: "user", Content: "what is this?", Images: [][]byte{png}},
	}, model.Config{Name: "llava:latest"})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}

	sent := f.last(t, "/api/chat")["messages"].([]any)
	imgs := sent[0].(map[string]any)["images"].([]any)
	if len(imgs) != 1 {
		t.Fatalf("expected 1 image, got %d", len(imgs))
	}
	encoded, ok := imgs[0].(string)
	if !ok {
		t.Fatalf("image should be base64 text on the wire, got %T", imgs[0])
	}
	decoded, err := base64Decode(encoded)
	if err != nil {
		t.Fatalf("image is not valid base64: %v", err)
	}
	if string(decoded) != string(png) {
		t.Error("image bytes did not survive the round trip")
	}
}

// TestNonVisionModelRejectsImages verifies a text-only model is told why the
// image was refused, instead of the request failing deep inside Ollama.
func TestNonVisionModelRejectsImages(t *testing.T) {
	f := newFakeOllama().handle("/api/show",
		jsonShower(`{"capabilities":["completion"]}`))
	o := f.start(t)

	_, err := o.Chat(context.Background(), []*commonv1.Message{
		{Role: "user", Content: "what is this?", Images: [][]byte{[]byte("\x89PNG\r\n\x1a\ndata")}},
	}, model.Config{Name: "gemma3:4b"})

	if err == nil {
		t.Fatal("expected an error for a non-vision model")
	}
	visErr, ok := err.(*VisionError)
	if !ok {
		t.Fatalf("error = %T (%v), want *VisionError", err, err)
	}
	if visErr.Reason != "model_not_vision" {
		t.Errorf("reason = %q, want model_not_vision", visErr.Reason)
	}
	// The rejection must happen before the provider is called.
	if len(f.requests["/api/chat"]) != 0 {
		t.Error("chat was sent despite the vision rejection")
	}
}

// TestImageValidation covers the payload checks that run before the provider
// sees the bytes.
func TestImageValidation(t *testing.T) {
	validPNG := []byte("\x89PNG\r\n\x1a\n" + strings.Repeat("x", 32))

	cases := []struct {
		name   string
		images [][]byte
		reason string
	}{
		{"empty payload", [][]byte{{}}, "empty_image"},
		{"not an image", [][]byte{[]byte("this is plain text")}, "unsupported_format"},
		{"truncated png", [][]byte{[]byte("\x89PNG")}, "unsupported_format"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			err := ValidateImages(0, c.images)
			if err == nil {
				t.Fatal("expected rejection")
			}
			if visErr := err.(*VisionError); visErr.Reason != c.reason {
				t.Errorf("reason = %q, want %q", visErr.Reason, c.reason)
			}
		})
	}

	t.Run("too many images", func(t *testing.T) {
		many := make([][]byte, MaxImagesPerMessage+1)
		for i := range many {
			many[i] = validPNG
		}
		if err := ValidateImages(0, many); err == nil {
			t.Fatal("expected rejection")
		}
	})

	t.Run("valid formats accepted", func(t *testing.T) {
		for name, img := range map[string][]byte{
			"png":  validPNG,
			"jpeg": {0xff, 0xd8, 0xff, 0xe0, 0x00},
			"gif":  []byte("GIF89a...."),
			"bmp":  []byte("BM...."),
			"webp": append([]byte("RIFF\x00\x00\x00\x00WEBP"), 'x'),
			"avif": append([]byte("\x00\x00\x00\x20ftypavif"), 'x'),
		} {
			if err := ValidateImages(0, [][]byte{img}); err != nil {
				t.Errorf("%s should be accepted: %v", name, err)
			}
		}
	})
}

// TestKeepAlive covers the model residency hint: a duration string is
// forwarded, the -1 sentinel survives, and an empty hint stays off the wire.
func TestKeepAlive(t *testing.T) {
	for _, in := range []string{"5m", "30s", "1h", "0", "-1"} {
		f := newFakeOllama().ndjson("/api/chat", okChat)
		o := f.start(t)
		if _, err := o.Chat(context.Background(), userTurn("hi"), model.Config{
			Name: "m", KeepAlive: in,
		}); err != nil {
			t.Fatalf("Chat(%s): %v", in, err)
		}
		if _, present := f.last(t, "/api/chat")["keep_alive"]; !present {
			t.Errorf("keep_alive %q should be sent", in)
		}
	}

	t.Run("empty is omitted", func(t *testing.T) {
		f := newFakeOllama().ndjson("/api/chat", okChat)
		o := f.start(t)
		if _, err := o.Chat(context.Background(), userTurn("hi"), model.Config{Name: "m"}); err != nil {
			t.Fatalf("Chat: %v", err)
		}
		if v, present := f.last(t, "/api/chat")["keep_alive"]; present {
			t.Errorf("keep_alive should be omitted, got %v", v)
		}
	})

	t.Run("invalid is rejected", func(t *testing.T) {
		f := newFakeOllama().ndjson("/api/chat", okChat)
		o := f.start(t)
		_, err := o.Chat(context.Background(), userTurn("hi"), model.Config{
			Name: "m", KeepAlive: "not-a-duration",
		})
		if err == nil {
			t.Fatal("expected an error for a malformed keep_alive")
		}
	})
}

// TestStreamEvents covers the streaming callback: incremental text, a
// terminal done event, and propagation of a caller abort.
func TestStreamEvents(t *testing.T) {
	t.Run("deltas then done", func(t *testing.T) {
		f := newFakeOllama().ndjson("/api/chat",
			`{"message":{"role":"assistant","content":"Hel"}}`,
			`{"message":{"role":"assistant","content":"lo"}}`,
			`{"message":{"role":"assistant","content":"!"},"done":true,"eval_count":3,"eval_duration":1000000000}`,
		)
		o := f.start(t)

		var content, thinking strings.Builder
		done := 0
		err := o.ChatStream(context.Background(), userTurn("hi"), model.Config{Name: "m"},
			func(ev StreamEvent) error {
				content.WriteString(ev.Content)
				thinking.WriteString(ev.Thinking)
				if ev.Done {
					done++
				}
				return nil
			})
		if err != nil {
			t.Fatalf("ChatStream: %v", err)
		}
		if content.String() != "Hello!" {
			t.Errorf("streamed content = %q, want Hello!", content.String())
		}
		if done != 1 {
			t.Errorf("done events = %d, want exactly 1", done)
		}
		if !f.last(t, "/api/chat")["stream"].(bool) {
			t.Error("streaming request should set stream=true")
		}
	})

	t.Run("caller abort stops generation", func(t *testing.T) {
		f := newFakeOllama().ndjson("/api/chat",
			`{"message":{"role":"assistant","content":"a"}}`,
			`{"message":{"role":"assistant","content":"b"}}`,
		)
		o := f.start(t)

		seen := 0
		abort := context.Canceled
		err := o.ChatStream(context.Background(), userTurn("hi"), model.Config{Name: "m"},
			func(ev StreamEvent) error {
				seen++
				if seen == 1 {
					return abort
				}
				return nil
			})
		if err == nil {
			t.Fatal("expected the abort to surface")
		}
		if seen != 1 {
			t.Errorf("callback ran %d times, want 1 before the abort", seen)
		}
	})
}

// TestUnloadEvictsLoadedModels covers freeing VRAM: only the named models are
// evicted, and an empty request unloads everything.
func TestUnloadEvictsLoadedModels(t *testing.T) {
	f := newFakeOllama().jsonBody("/api/ps",
		`{"models":[{"name":"gemma4:12b","model":"gemma4:12b"},{"name":"llava:latest","model":"llava:latest"}]}`).
		ndjson("/api/generate", `{"done":true}`)
	o := f.start(t)

	n, err := o.Unload(context.Background(), []string{"gemma4:12b"})
	if err != nil {
		t.Fatalf("Unload: %v", err)
	}
	if n != 1 {
		t.Errorf("unloaded = %d, want 1", n)
	}
	if got := f.last(t, "/api/generate")["model"]; got != "gemma4:12b" {
		t.Errorf("unloaded model = %v, want gemma4:12b", got)
	}
	// A zero keep_alive is what evicts the model.
	switch ka := f.last(t, "/api/generate")["keep_alive"].(type) {
	case float64:
		if ka != 0 {
			t.Errorf("keep_alive = %v, want 0", ka)
		}
	case string:
		if ka != "0s" {
			t.Errorf("keep_alive = %q, want 0s", ka)
		}
	default:
		t.Errorf("keep_alive = %v, want a zero duration", ka)
	}
}

// TestCapabilitiesCaching covers the Show-based capability lookup: the flags
// are read from provider metadata and cached, so a repeated lookup does not
// re-query.
func TestCapabilitiesCaching(t *testing.T) {
	f := newFakeOllama().handle("/api/show",
		jsonShower(`{"capabilities":["completion","vision","tools","thinking"],`+
			`"projector_info":{"clip-vit-b-32":{}},"model_info":{"clip.vision.context_length":576}}`))
	o := f.start(t)

	caps := o.Capabilities(context.Background(), "llava")
	if !caps.Known || !caps.Vision || !caps.Tools || !caps.Thinking {
		t.Fatalf("capabilities not parsed: %+v", caps)
	}
	if !caps.HasProjector {
		t.Error("projector should be detected")
	}
	if caps.ContextLength != 576 {
		t.Errorf("context length = %d, want 576", caps.ContextLength)
	}

	before := len(f.requests["/api/show"])
	o.Capabilities(context.Background(), "llava")
	if after := len(f.requests["/api/show"]); after != before {
		t.Errorf("second lookup re-queried the provider (%d -> %d)", before, after)
	}
}

// TestUnknownCapabilitiesArePermissive verifies an unknown model is allowed
// through rather than blocked, since provider metadata can be missing.
func TestUnknownCapabilitiesArePermissive(t *testing.T) {
	// A 404 is how Ollama reports a model that is not installed.
	f := newFakeOllama().handle("/api/show", func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, `{"error":"model 'ghost' not found"}`, http.StatusNotFound)
	})
	o := f.start(t)

	caps := o.Capabilities(context.Background(), "ghost")
	if caps.Known {
		t.Error("capabilities should be unknown for a missing model")
	}
	if !caps.SupportsImages() {
		t.Error("an unknown model should not be blocked from images")
	}
	if !caps.SupportsThinking() {
		t.Error("an unknown model should not be blocked from thinking")
	}
}

// TestErrorClassification covers mapping provider failures onto gRPC codes so
// a missing model is not reported as a dead server.
func TestErrorClassification(t *testing.T) {
	cases := []struct {
		name   string
		status int
		want   string
	}{
		{"model not found", 404, "NotFound"},
		{"bad request", 400, "InvalidArgument"},
		{"server down", 503, "Unavailable"},
		{"internal error", 500, "Unavailable"},
		{"rate limited", 429, "ResourceExhausted"},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			f := newFakeOllama().handle("/api/chat", func(w http.ResponseWriter, r *http.Request) {
				w.WriteHeader(c.status)
				_, _ = w.Write([]byte(`{"error":"boom"}`))
			})
			o := f.start(t)

			// The adapter returns a typed ProviderError; the gRPC layer is
			// what converts it, so exercise that conversion here.
			_, err := o.Chat(context.Background(), userTurn("hi"), model.Config{Name: "m"})
			if err == nil {
				t.Fatal("expected an error")
			}
			converted := GRPCStatus(err, "chat failed")
			if got := grpcCodeName(converted); got != c.want {
				t.Errorf("code = %s, want %s (err: %v)", got, c.want, converted)
			}
		})
	}
}

// ---- helpers ---------------------------------------------------------------

func userTurn(content string) []*commonv1.Message {
	return []*commonv1.Message{{Role: "user", Content: content}}
}

func jsonShower(body string) func(http.ResponseWriter, *http.Request) {
	return func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(body))
	}
}

package server

import (
	"context"
	"encoding/json"
	"io"
	"math"
	"net/http"
	"net/http/httptest"
	"net/url"
	"testing"

	"github.com/mohammedaouamri5/aurora-llm/internal/llm"
	"github.com/mohammedaouamri5/aurora-llm/internal/model"
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	api "github.com/ollama/ollama/api"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

func TestCleanTitle(t *testing.T) {
	cases := []struct {
		in   string
		want string
	}{
		{"  gardening tips   ", "gardening tips"},
		{"Title: cooking", "cooking"},
		{`"Recipes for dinner"`, "Recipes for dinner"},
		{"“quoted title”", "quoted title"},
		{"dash surrounded -", "dash surrounded"},
		{"\u2014 em dashes \u2014", "em dashes"},
		{"short line", "short line"},
		{"a title with exactly forty runes to check the truncation-----", "a title with exactly forty runes to chec"},
		{"", ""},
		{"   ", ""},
	}
	for _, c := range cases {
		if got := cleanTitle(c.in); got != c.want {
			t.Errorf("cleanTitle(%q) = %q, want %q", c.in, got, c.want)
		}
	}
}

func TestFromProtoDefaults(t *testing.T) {
	if got := model.FromProto(nil, model.DefaultTitle); got.Name != "gemma3:270m" {
		t.Errorf("nil config should fall back to defaults, got %+v", got)
	}
	if got := model.FromProto(&llmv1.ModelConfig{
		Options: map[string]string{"provider": model.ProviderStudio},
	}, model.DefaultChat); got.Provider != model.ProviderStudio {
		t.Errorf("provider option not honored: %+v", got)
	}
	if got := model.FromProto(&llmv1.ModelConfig{
		Name: "gpt-x", Options: map[string]string{},
	}, model.DefaultChat); got.Provider != model.ProviderOllama {
		t.Errorf("provider should default to ollama: %+v", got)
	}
}

func newOllamaServer(t *testing.T, handler func(body map[string]any) http.HandlerFunc) *httptest.Server {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/chat" {
			http.NotFound(w, r)
			return
		}
		var body map[string]any
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode ollama chat request: %v", err)
		}
		handler(body)(w, r)
	}))
	return ts
}

func ollamaAdapterFor(t *testing.T, ts *httptest.Server) *llm.Ollama {
	u, err := url.Parse(ts.URL)
	if err != nil {
		t.Fatal(err)
	}
	return llm.NewOllamaClient(api.NewClient(u, ts.Client()))
}

func chatOK(w http.ResponseWriter, r *http.Request) {
	w.Header().Set("Content-Type", "application/x-ndjson")
	_, _ = w.Write([]byte(`{"model":"m","message":{"role":"assistant","content":"hello there","thinking":"work it out"}}`))
}

func TestOllamaChat(t *testing.T) {
	ts := newOllamaServer(t, func(body map[string]any) http.HandlerFunc {
		if body["model"] != "gemma4:12b" {
			t.Errorf("model = %v, want gemma4:12b", body["model"])
		}
		return chatOK
	})
	defer ts.Close()

	s := NewService(ollamaAdapterFor(t, ts), llm.NewStudio(""))
	resp, err := s.Chat(context.Background(), &llmv1.ChatRequest{
		Messages: []*commonv1.Message{{Role: "user", Content: "hi"}},
	})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}
	if resp.Content != "hello there" {
		t.Errorf("content = %q", resp.Content)
	}
	if resp.Thinking != "work it out" {
		t.Errorf("thinking = %q", resp.Thinking)
	}
}

func TestOllamaChatMapping(t *testing.T) {
	seen := make(chan map[string]any, 1)
	ts := newOllamaServer(t, func(body map[string]any) http.HandlerFunc {
		seen <- body
		return chatOK
	})
	defer ts.Close()

	s := NewService(ollamaAdapterFor(t, ts), llm.NewStudio(""))
	req := llmv1.ChatRequest{
		ModelConfig: &llmv1.ModelConfig{
			Name:     "gemma4:12b",
			Thinking: true,
		},
		Messages: []*commonv1.Message{
			{
				Role:     "user",
				Content:  "hi",
				Thinking: "old thought",
				ToolName: "search",
				ToolCalls: []*commonv1.ToolCall{
					{Name: "search", Arguments: `{"q":"x"}`},
				},
			},
		},
	}
	if _, err := s.Chat(context.Background(), &req); err != nil {
		t.Fatalf("Chat: %v", err)
	}

	body := <-seen
	msgs := body["messages"].([]any)
	m := msgs[0].(map[string]any)
	if m["role"] != "user" || m["content"] != "hi" {
		t.Errorf("message mapping wrong: %v", m)
	}
	if m["thinking"] != "old thought" {
		t.Errorf("thinking = %v", m["thinking"])
	}
	if m["tool_name"] != "search" {
		t.Errorf("tool_name = %v", m["tool_name"])
	}
	if _, ok := body["think"]; !ok {
		t.Errorf("think should be set when thinking enabled: %v", body)
	}
	if body["stream"] != false {
		t.Errorf("stream = %v, want false", body["stream"])
	}
}

func TestOllamaServerDown(t *testing.T) {
	s := NewService(llm.NewOllamaClient(api.NewClient(mustURL(t, "http://127.0.0.1:1"), http.DefaultClient)), llm.NewStudio(""))
	_, err := s.Chat(context.Background(), &llmv1.ChatRequest{
		Messages: []*commonv1.Message{{Role: "user", Content: "hi"}},
	})
	if status.Code(err) != codes.Unavailable {
		t.Errorf("code = %v, want Unavailable", status.Code(err))
	}
}

func TestChatInvalidArgument(t *testing.T) {
	s := NewService(&llm.Ollama{}, llm.NewStudio(""))
	_, err := s.Chat(context.Background(), &llmv1.ChatRequest{})
	if status.Code(err) != codes.InvalidArgument {
		t.Errorf("code = %v, want InvalidArgument", status.Code(err))
	}
}

func TestStudioChat(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/v0/chat/completions" {
			http.NotFound(w, r)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{
			"id":"1","object":"chat.completion","created":1,"model":"m",
			"choices":[{"index":0,"message":{"role":"assistant","content":"studio reply"}}],
			"usage":{"prompt_tokens":1,"completion_tokens":2,"total_tokens":3},
			"stats":{"tokens_per_second":10.5,"stop_reason":"stop"},
			"model_info":{"arch":"x","quant":"q","format":"f","context_length":4096},
			"runtime":{"name":"n","version":"v","supported_formats":["a","b"]}
		}`))
	}))
	defer ts.Close()

	s := NewService(&llm.Ollama{}, llm.NewStudio(ts.URL))
	resp, err := s.Chat(context.Background(), &llmv1.ChatRequest{
		Messages: []*commonv1.Message{{Role: "user", Content: "hi"}},
		ModelConfig: &llmv1.ModelConfig{
			Name:        "granite-3.0-2b-instruct",
			Temperature: 0.8,
			MaxTokens:   100,
			Options:     map[string]string{"provider": model.ProviderStudio},
		},
	})
	if err != nil {
		t.Fatalf("Chat: %v", err)
	}
	if resp.Content != "studio reply" {
		t.Errorf("content = %q", resp.Content)
	}
}

func TestStudioNoChoices(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`{"choices":[]}`))
	}))
	defer ts.Close()

	s := NewService(&llm.Ollama{}, llm.NewStudio(ts.URL))
	_, err := s.Chat(context.Background(), &llmv1.ChatRequest{
		Messages: []*commonv1.Message{{Role: "user", Content: "hi"}},
		ModelConfig: &llmv1.ModelConfig{
			Options: map[string]string{"provider": model.ProviderStudio},
		},
	})
	if err == nil {
		t.Fatal("expected an error for empty choices")
	}
}

func TestGenerateTitle(t *testing.T) {
	ts := newOllamaServer(t, func(body map[string]any) http.HandlerFunc {
		msgs := body["messages"].([]any)
		sys := msgs[0].(map[string]any)
		if sys["content"] != titlePrompt {
			t.Errorf("system prompt = %q", sys["content"])
		}
		last := msgs[len(msgs)-1].(map[string]any)
		if last["content"] != "Title for this conversation:" {
			t.Errorf("trailing prompt = %q", last["content"])
		}
		return chatOK
	})
	defer ts.Close()

	s := NewService(ollamaAdapterFor(t, ts), llm.NewStudio(""))
	resp, err := s.GenerateTitle(context.Background(), &llmv1.GenerateTitleRequest{
		Messages: []*commonv1.Message{
			{Role: "user", Content: "how do I garden?"},
			{Role: "assistant", Content: "start small"},
			{Role: "user", Content: "which soil?"},
		},
	})
	if err != nil {
		t.Fatalf("GenerateTitle: %v", err)
	}
	if resp.Title != "hello there" {
		t.Errorf("title = %q", resp.Title)
	}
}

func TestGenerateTitleFallbackOnFailure(t *testing.T) {
	ts := newOllamaServer(t, func(body map[string]any) http.HandlerFunc {
		return func(w http.ResponseWriter, r *http.Request) {
			http.Error(w, `{"error":"boom"}`, http.StatusInternalServerError)
		}
	})
	defer ts.Close()

	s := NewService(ollamaAdapterFor(t, ts), llm.NewStudio(""))
	resp, err := s.GenerateTitle(context.Background(), &llmv1.GenerateTitleRequest{
		Messages: []*commonv1.Message{{Role: "user", Content: "how do I garden?"}},
	})
	if err != nil {
		t.Fatalf("GenerateTitle: %v", err)
	}
	if resp.Title != "how do I garden?" {
		t.Errorf("title should fall back to first user message, got %q", resp.Title)
	}
}

func TestGenerateTitleInvalidArgument(t *testing.T) {
	s := NewService(&llm.Ollama{}, llm.NewStudio(""))
	_, err := s.GenerateTitle(context.Background(), &llmv1.GenerateTitleRequest{
		Messages: []*commonv1.Message{{Role: "assistant", Content: "hi"}},
	})
	if status.Code(err) != codes.InvalidArgument {
		t.Errorf("code = %v, want InvalidArgument", status.Code(err))
	}
}

func TestOllamaEmbed(t *testing.T) {
	ts := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path != "/api/embed" {
			http.NotFound(w, r)
			return
		}
		var body map[string]any
		if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
			t.Fatalf("decode embed request: %v", err)
		}
		if body["model"] != model.DefaultEmbed.Name {
			t.Errorf("model = %v, want %s", body["model"], model.DefaultEmbed.Name)
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"model":"nomic-embed-text","embeddings":[[0.1,0.2],[0.3,0.4]]}`))
	}))
	defer ts.Close()

	s := NewService(ollamaAdapterFor(t, ts), llm.NewStudio(""))
	resp, err := s.Embed(context.Background(), &llmv1.EmbedRequest{Texts: []string{"a", "b"}})
	if err != nil {
		t.Fatalf("Embed: %v", err)
	}
	if len(resp.GetVectors()) != 2 {
		t.Fatalf("expected 2 vectors, got %d", len(resp.GetVectors()))
	}
	if got := resp.GetVectors()[1].GetValues(); len(got) != 2 || math.Abs(float64(got[1])-0.4) > 1e-6 {
		t.Fatalf("unexpected second vector: %v", got)
	}
}

func TestEmbedInvalidArgument(t *testing.T) {
	s := NewService(&llm.Ollama{}, llm.NewStudio(""))
	_, err := s.Embed(context.Background(), &llmv1.EmbedRequest{})
	if status.Code(err) != codes.InvalidArgument {
		t.Fatalf("code = %v, want InvalidArgument", status.Code(err))
	}
}

// ---- gateway additions: streaming, usage, capabilities -------------------

// fakeStream implements the server side of a server-streaming RPC.
type fakeStream struct {
	grpc.ServerStream
	ctx      context.Context
	events   []*llmv1.ChatStreamResponse
	sendErr  error
	received int
}

func (f *fakeStream) Context() context.Context { return f.ctx }

func (f *fakeStream) Send(ev *llmv1.ChatStreamResponse) error {
	if f.sendErr != nil {
		return f.sendErr
	}
	f.events = append(f.events, ev)
	return nil
}

func (f *fakeStream) Recv() (*llmv1.ChatStreamResponse, error) {
	if f.received >= len(f.events) {
		return nil, io.EOF
	}
	ev := f.events[f.received]
	f.received++
	return ev, nil
}

func mustURL(t *testing.T, s string) *url.URL {
	t.Helper()
	u, err := url.Parse(s)
	if err != nil {
		t.Fatal(err)
	}
	return u
}

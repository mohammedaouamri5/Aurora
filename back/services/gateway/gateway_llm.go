package main

import (
	"encoding/base64"
	"encoding/json"
	"fmt"
	"io"
	"net/http"
	"strings"

	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
)

// Aliases for the shared proto types, so the handler code reads cleanly
// without shadowing the gateway's own JSON-facing Message and ToolCall types.
type (
	commonMessage  = commonv1.Message
	protoToolCall  = commonv1.ToolCall
	commonToolCall = commonv1.ToolCall
)

// maxLLMRequestBytes bounds an inbound chat request. Images are base64 in the
// JSON body, so this is deliberately generous but still finite.
const maxLLMRequestBytes = 96 << 20

// llmTool is a tool declaration in the JSON API.
type llmTool struct {
	Name        string `json:"name"`
	Description string `json:"description"`
	// Parameters is a raw JSON Schema object, forwarded to the provider
	// unchanged.
	Parameters json.RawMessage `json:"parameters,omitempty"`
}

// llmChatRequest is the JSON body of POST /api/v1/llm/chat and
// POST /api/v1/llm/stream.
//
// Messages carry either a data URL or a bare base64 string in Images, so a
// browser can send a FileReader result without any extra encoding step.
type llmChatRequest struct {
	Messages []*chatMessage `json:"messages"`
	Model    string         `json:"model"`
	// Reasoning controls the thinking stage: "auto" leaves the model default
	// alone, "on" forces it, "off" suppresses it.
	Reasoning string `json:"reasoning,omitempty"`
	// ReasoningLevel is "low", "medium" or "high" for models that grade it.
	ReasoningLevel string            `json:"reasoningLevel,omitempty"`
	KeepAlive      string            `json:"keepAlive,omitempty"`
	Temperature    *float32          `json:"temperature,omitempty"`
	MaxTokens      int               `json:"maxTokens,omitempty"`
	Options        map[string]string `json:"options,omitempty"`
	Tools          []llmTool         `json:"tools,omitempty"`
}

// chatMessage is one turn of the conversation in the JSON API.
type chatMessage struct {
	Role      string     `json:"role"`
	Content   string     `json:"content"`
	Thinking  string     `json:"thinking,omitempty"`
	ToolName  string     `json:"toolName,omitempty"`
	ToolCalls []ToolCall `json:"tool_calls,omitempty"`
	// Images holds data URLs or bare base64 payloads.
	Images []string `json:"images,omitempty"`
}

// llmUsage is the token accounting returned to the client.
type llmUsage struct {
	PromptTokens     int     `json:"promptTokens"`
	CompletionTokens int     `json:"completionTokens"`
	TotalTokens      int     `json:"totalTokens"`
	TokensPerSecond  float64 `json:"tokensPerSecond,omitempty"`
	DoneReason       string  `json:"doneReason,omitempty"`
}

// llmChatResponse is the JSON body returned by a completed chat.
type llmChatResponse struct {
	Content   string     `json:"content"`
	Thinking  string     `json:"thinking,omitempty"`
	ToolCalls []ToolCall `json:"tool_calls,omitempty"`
	Model     string     `json:"model,omitempty"`
	Usage     *llmUsage  `json:"usage,omitempty"`
}

// llmStreamEvent is one server-sent event of the streaming endpoint. Every
// frame is the same shape so a client can decode it without branching on
// framing; Type says how to read it:
//
//	"reasoning" - incremental reasoning text, on its own channel
//	"delta"     - incremental answer text
//	"done"      - terminal frame, carrying Model, Usage and ToolCalls
//	"error"     - a failure that happened after the response had started
type llmStreamEvent struct {
	Type string `json:"type"`
	// Text carries the incremental text for a "delta" or "reasoning" frame.
	Text string `json:"text,omitempty"`
	// Done is true only on the terminal frame, so a client can distinguish a
	// clean finish from a stream that was cut off.
	Done bool `json:"done,omitempty"`
	// Error is set on an "error" frame.
	Error     string     `json:"error,omitempty"`
	Model     string     `json:"model,omitempty"`
	ToolCalls []ToolCall `json:"tool_calls,omitempty"`
	Usage     *llmUsage  `json:"usage,omitempty"`
}

// toProto converts the JSON request into the gRPC model config, mapping the
// reasoning string onto the tri-state enum.
func (r *llmChatRequest) toProto() *llmv1.ModelConfig {
	cfg := &llmv1.ModelConfig{
		Name:         r.Model,
		MaxTokens:    int32(r.MaxTokens),
		KeepAlive:    r.KeepAlive,
		ThinkingMode: thinkingModeFromString(r.Reasoning),
	}
	// Temperature is a pointer so an explicit 0 is distinguishable from
	// "unset": proto3 cannot tell the two apart otherwise.
	if r.Temperature != nil {
		cfg.Temperature = *r.Temperature
	}
	cfg.ThinkingLevel = r.ReasoningLevel

	for k, v := range r.Options {
		if cfg.Options == nil {
			cfg.Options = map[string]string{}
		}
		cfg.Options[k] = v
	}
	for _, t := range r.Tools {
		if strings.TrimSpace(t.Name) == "" {
			continue
		}
		params := ""
		if len(t.Parameters) > 0 {
			params = string(t.Parameters)
		}
		cfg.Tools = append(cfg.Tools, &llmv1.Tool{
			Name:        t.Name,
			Description: t.Description,
			Parameters:  params,
		})
	}
	return cfg
}

// thinkingModeFromString maps the JSON reasoning field. An unrecognised value
// is treated as auto rather than rejected, so a client sending "true" from an
// older build still works.
func thinkingModeFromString(v string) llmv1.ThinkingMode {
	switch strings.ToLower(strings.TrimSpace(v)) {
	case "on", "true", "enabled", "always":
		return llmv1.ThinkingMode_THINKING_MODE_ENABLED
	case "off", "false", "disabled", "never":
		return llmv1.ThinkingMode_THINKING_MODE_DISABLED
	default:
		return llmv1.ThinkingMode_THINKING_MODE_AUTO
	}
}

// parseMessages converts the JSON messages, decoding image attachments.
func (r *llmChatRequest) parseMessages() ([]*commonMessage, error) {
	if len(r.Messages) == 0 {
		return nil, fmt.Errorf("at least one message is required")
	}
	out := make([]*commonMessage, 0, len(r.Messages))
	for i, m := range r.Messages {
		msg := &commonMessage{
			Role:     m.Role,
			Content:  m.Content,
			Thinking: m.Thinking,
			ToolName: m.ToolName,
		}
		for j, img := range m.Images {
			raw, err := decodeImagePayload(img)
			if err != nil {
				return nil, fmt.Errorf("message %d image %d: %w", i, j, err)
			}
			msg.Images = append(msg.Images, raw)
		}
		for _, tc := range m.ToolCalls {
			msg.ToolCalls = append(msg.ToolCalls, &protoToolCall{
				Name:      tc.Name,
				Arguments: tc.Arguments,
			})
		}
		out = append(out, msg)
	}
	return out, nil
}

// decodeImagePayload accepts a data URL ("data:image/png;base64,...") or a
// bare base64 string, and returns the raw bytes.
func decodeImagePayload(s string) ([]byte, error) {
	s = strings.TrimSpace(s)
	if s == "" {
		return nil, fmt.Errorf("empty image payload")
	}
	// Strip the data URL prefix, keeping only the base64 part.
	if strings.HasPrefix(s, "data:") {
		idx := strings.Index(s, ",")
		if idx < 0 {
			return nil, fmt.Errorf("malformed data URL")
		}
		s = s[idx+1:]
	}
	// The standard alphabet is the common case; URL-safe base64 is accepted
	// too since some browsers emit it for large payloads.
	if raw, err := base64.StdEncoding.DecodeString(s); err == nil {
		return raw, nil
	}
	raw, err := base64.RawStdEncoding.DecodeString(s)
	if err != nil {
		return nil, fmt.Errorf("not valid base64: %w", err)
	}
	return raw, nil
}

// usageToJSON converts the proto usage block.
func usageToJSON(u *llmv1.Usage) *llmUsage {
	if u == nil {
		return nil
	}
	return &llmUsage{
		PromptTokens:     int(u.GetPromptTokens()),
		CompletionTokens: int(u.GetCompletionTokens()),
		TotalTokens:      int(u.GetTotalTokens()),
		TokensPerSecond:  u.GetTokensPerSecond(),
		DoneReason:       u.GetDoneReason(),
	}
}

// ---- handlers --------------------------------------------------------------

// handleLLMChat proxies a unary completion.
func (gw *Gateway) handleLLMChat(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	var req llmChatRequest
	if err := decodeJSON(r, &req); err != nil {
		writePlain(w, http.StatusBadRequest, `{"error":"invalid JSON body"}`)
		return
	}
	messages, err := req.parseMessages()
	if err != nil {
		writePlain(w, http.StatusBadRequest, fmt.Sprintf(`{"error":%q}`, err.Error()))
		return
	}

	resp, err := gw.cli.LLM.Chat(gw.outgoingCtx(r.Context()), &llmv1.ChatRequest{
		Messages:    messages,
		ModelConfig: req.toProto(),
	})
	if err != nil {
		writeErr(w, err)
		return
	}

	writeJSON(w, http.StatusOK, llmChatResponse{
		Content:   resp.GetContent(),
		Thinking:  resp.GetThinking(),
		ToolCalls: toolCallsToJSON(resp.GetToolCalls()),
		Model:     resp.GetModel(),
		Usage:     usageToJSON(resp.GetUsage()),
	})
}

// handleLLMStream proxies a completion as server-sent events, so a browser can
// render tokens as they arrive.
//
// Each event is a JSON object with a "type" of "delta", "reasoning" or "done",
// followed by the corresponding text or a terminal payload. A provider error
// that happens mid-stream is emitted as an "error" event, because the response
// status line has already been sent by then.
func (gw *Gateway) handleLLMStream(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	var req llmChatRequest
	if err := decodeJSON(r, &req); err != nil {
		writePlain(w, http.StatusBadRequest, `{"error":"invalid JSON body"}`)
		return
	}
	messages, err := req.parseMessages()
	if err != nil {
		writePlain(w, http.StatusBadRequest, fmt.Sprintf(`{"error":%q}`, err.Error()))
		return
	}

	// The client context governs the stream: a browser disconnect cancels the
	// downstream call, which stops the model from generating further tokens.
	stream, err := gw.cli.LLM.ChatStream(gw.outgoingCtx(r.Context()), &llmv1.ChatStreamRequest{
		Messages:    messages,
		ModelConfig: req.toProto(),
	})
	if err != nil {
		writeErr(w, err)
		return
	}

	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("Connection", "keep-alive")
	// Stops nginx from buffering the stream into uselessness.
	w.Header().Set("X-Accel-Buffering", "no")
	w.WriteHeader(http.StatusOK)

	flusher, canFlush := w.(http.Flusher)
	emit := func(v any) bool {
		b, err := json.Marshal(v)
		if err != nil {
			return false
		}
		if _, err := fmt.Fprintf(w, "data: %s\n\n", b); err != nil {
			return false
		}
		if canFlush {
			flusher.Flush()
		}
		return true
	}

	for {
		ev, err := stream.Recv()
		if err == io.EOF {
			return
		}
		if err != nil {
			// Mid-stream failures can no longer change the status code.
			emit(llmStreamEvent{Type: "error", Error: err.Error()})
			return
		}
		// Reasoning is a separate channel so a UI can show it distinctly
		// from the answer rather than interleaved with it.
		if t := ev.GetThinking(); t != "" {
			if !emit(llmStreamEvent{Type: "reasoning", Text: t}) {
				return
			}
		}
		if t := ev.GetContent(); t != "" {
			if !emit(llmStreamEvent{Type: "delta", Text: t}) {
				return
			}
		}
		if ev.GetDone() {
			// A single terminal frame carries everything the caller needs to
			// finish: the model that answered, the token accounting, any tool
			// calls to execute, and an explicit done flag. Emitting a separate
			// marker afterwards would leave the client unable to tell a clean
			// finish from a truncated stream.
			emit(llmStreamEvent{
				Type:      "done",
				Done:      true,
				Model:     ev.GetModel(),
				ToolCalls: toolCallsToJSON(ev.GetToolCalls()),
				Usage:     usageToJSON(ev.GetUsage()),
			})
			return
		}
	}
}

// handleLLMShowModel reports one model's capabilities, so a client can decide
// whether to offer image attachments, a reasoning toggle or tools.
func (gw *Gateway) handleLLMShowModel(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	name := strings.TrimSpace(r.URL.Query().Get("model"))
	if name == "" {
		writePlain(w, http.StatusBadRequest, `{"error":"model query parameter is required"}`)
		return
	}

	resp, err := gw.cli.LLM.ShowModel(gw.outgoingCtx(r.Context()), &llmv1.ShowModelRequest{
		Provider: r.URL.Query().Get("provider"),
		Name:     name,
	})
	if err != nil {
		writeErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{
		"model":         modelInfoToJSON(resp.GetInfo()),
		"capabilities":  resp.GetCapabilities(),
		"hasProjector":  resp.GetHasProjector(),
		"loaded":        resp.GetLoaded(),
		"loadedContext": resp.GetLoadedContextLength(),
	})
}

// handleLLMUnload releases models from provider memory, freeing VRAM without
// deleting them.
func (gw *Gateway) handleLLMUnload(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	var body struct {
		Models []string `json:"models"`
	}
	if err := decodeJSON(r, &body); err != nil {
		writePlain(w, http.StatusBadRequest, `{"error":"invalid JSON body"}`)
		return
	}

	resp, err := gw.cli.LLM.Unload(gw.outgoingCtx(r.Context()), &llmv1.UnloadRequest{Models: body.Models})
	if err != nil {
		writeErr(w, err)
		return
	}
	writeJSON(w, http.StatusOK, map[string]any{"unloaded": resp.GetUnloaded()})
}

// toolCallsToJSON converts proto tool calls for the JSON API.
func toolCallsToJSON(in []*commonToolCall) []ToolCall {
	if len(in) == 0 {
		return nil
	}
	out := make([]ToolCall, 0, len(in))
	for _, tc := range in {
		out = append(out, ToolCall{Name: tc.GetName(), Arguments: tc.GetArguments()})
	}
	return out
}

// modelInfoToJSON renders a ModelInfo, including its capability flags.
func modelInfoToJSON(m *llmv1.ModelInfo) map[string]any {
	if m == nil {
		return nil
	}
	return map[string]any{
		"provider":          m.GetProvider(),
		"name":              m.GetName(),
		"parameterSize":     m.GetParameterSize(),
		"family":            m.GetFamily(),
		"quantization":      m.GetQuantization(),
		"contextLength":     m.GetContextLength(),
		"sizeBytes":         m.GetSizeBytes(),
		"modifiedAt":        m.GetModifiedAt(),
		"vision":            m.GetVision(),
		"tools":             m.GetTools(),
		"thinking":          m.GetThinking(),
		"embedding":         m.GetEmbedding(),
		"capabilitiesKnown": m.GetCapabilitiesKnown(),
	}
}

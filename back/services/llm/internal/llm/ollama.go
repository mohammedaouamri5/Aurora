package llm

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"net"
	"strings"
	"time"

	"github.com/mohammedaouamri5/aurora-llm/internal/model"
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	ollama "github.com/ollama/ollama/api"
)

// DefaultRequestTimeout bounds a single non-streaming completion. Local
// models can be slow to load, so this is generous by default and overridable
// per call through the context deadline.
const DefaultRequestTimeout = 10 * time.Minute

// Ollama is the gateway adapter for a local or remote Ollama server. It
// carries per-provider concerns that outlive a single call: the client, a
// capability cache, and the request timeout.
type Ollama struct {
	client  *ollama.Client
	caps    *capabilityCache
	timeout time.Duration
}

// NewOllama builds the adapter from the environment (OLLAMA_HOST, defaulting
// to the host-native 127.0.0.1:11434) exactly like the monolith did.
func NewOllama() (*Ollama, error) {
	client, err := ollama.ClientFromEnvironment()
	if err != nil {
		return nil, err
	}
	return &Ollama{
		client:  client,
		caps:    newCapabilityCache(),
		timeout: DefaultRequestTimeout,
	}, nil
}

// NewOllamaClient wraps an explicit client, used by tests.
func NewOllamaClient(client *ollama.Client) *Ollama {
	return &Ollama{
		client:  client,
		caps:    newCapabilityCache(),
		timeout: DefaultRequestTimeout,
	}
}

// SetTimeout overrides the per-request timeout. A value <= 0 disables it,
// leaving the caller's context in charge.
func (o *Ollama) SetTimeout(d time.Duration) {
	o.timeout = d
}

// Capabilities exposes the capability cache for tests and warm-up.
func (o *Ollama) capCache() *capabilityCache { return o.caps }

// withTimeout applies the adapter's default timeout without shortening a
// deadline the caller already set.
func (o *Ollama) withTimeout(ctx context.Context) (context.Context, context.CancelFunc) {
	if o.timeout <= 0 {
		return context.WithCancel(ctx)
	}
	if _, ok := ctx.Deadline(); ok {
		return context.WithCancel(ctx)
	}
	return context.WithTimeout(ctx, o.timeout)
}

// Chat runs a non-streaming completion and collects the whole reply.
//
// Message mapping is faithful to the monolith's OLLAMA: role, content,
// thinking, images, tool calls and tool name. On top of that it plumbs the
// model options, the tri-state reasoning control, tool declarations and the
// keep-alive hint, and it validates image attachments before sending them.
func (o *Ollama) Chat(ctx context.Context, messages []*commonv1.Message, cfg model.Config) (Result, error) {
	req, err := o.buildChatRequest(ctx, messages, cfg, false)
	if err != nil {
		return Result{}, err
	}

	ctx, cancel := o.withTimeout(ctx)
	defer cancel()

	var (
		content   strings.Builder
		thinking  strings.Builder
		toolCalls []*commonv1.ToolCall
		usage     Usage
	)

	err = o.client.Chat(ctx, req, func(resp ollama.ChatResponse) error {
		content.WriteString(resp.Message.Content)
		thinking.WriteString(resp.Message.Thinking)
		if calls := fromOllamaToolCalls(resp.Message.ToolCalls); len(calls) > 0 {
			toolCalls = append(toolCalls, calls...)
		}
		if resp.Done {
			usage = usageFromOllama(resp)
		}
		return nil
	})
	if err != nil {
		return Result{}, ClassifyError(err)
	}

	return Result{
		Content:   content.String(),
		Thinking:  thinking.String(),
		ToolCalls: toolCalls,
		Usage:     usage,
		Model:     req.Model,
	}, nil
}

// ChatStream runs a streaming completion, invoking onEvent for every chunk
// Ollama produces. onEvent is called with content/thinking deltas and, on the
// terminal event, the accumulated tool calls and usage.
//
// Returning an error from onEvent aborts generation and is reported to the
// caller, which is how a disconnected client stops paying for tokens.
func (o *Ollama) ChatStream(ctx context.Context, messages []*commonv1.Message, cfg model.Config, onEvent func(StreamEvent) error) error {
	req, err := o.buildChatRequest(ctx, messages, cfg, true)
	if err != nil {
		return err
	}

	ctx, cancel := o.withTimeout(ctx)
	defer cancel()

	var usage Usage
	return ClassifyError(o.client.Chat(ctx, req, func(resp ollama.ChatResponse) error {
		if resp.Done {
			usage = usageFromOllama(resp)
		}
		return onEvent(StreamEvent{
			Content:   resp.Message.Content,
			Thinking:  resp.Message.Thinking,
			ToolCalls: fromOllamaToolCalls(resp.Message.ToolCalls),
			Done:      resp.Done,
			Usage:     usage,
			Model:     resp.Model,
		})
	}))
}

// buildChatRequest maps an Aurora request onto Ollama's wire format, applying
// the reasoning control, options, tools, keep-alive and image validation.
func (o *Ollama) buildChatRequest(ctx context.Context, messages []*commonv1.Message, cfg model.Config, stream bool) (*ollama.ChatRequest, error) {
	ollamaMessages, err := toOllamaMessages(messages, cfg, o)
	if err != nil {
		return nil, err
	}

	req := &ollama.ChatRequest{
		Model:    cfg.Name,
		Messages: ollamaMessages,
		Stream:   &stream,
	}

	// Options first, so explicit scalar fields can still fill gaps without
	// overriding what the caller pinned in the options map.
	req.Options = model.OptionsForOllama(cfg.Options)
	if req.Options == nil {
		req.Options = map[string]any{}
	}
	if cfg.Temperature > 0 {
		if _, ok := req.Options["temperature"]; !ok {
			req.Options["temperature"] = cfg.Temperature
		}
	}
	if cfg.MaxTokens > 0 {
		if _, ok := req.Options["num_predict"]; !ok {
			req.Options["num_predict"] = cfg.MaxTokens
		}
	}

	// Tri-state reasoning: nil leaves the model default untouched, which is
	// what ThinkingAuto asks for. Only a thinking-capable model gets an
	// explicit level, since other models reject a non-boolean value.
	if v, ok := thinkValue(cfg); ok {
		req.Think = &ollama.ThinkValue{Value: v}
	}

	if tools := toOllamaTools(cfg.Tools); len(tools) > 0 {
		req.Tools = tools
	}

	if raw, ok := keepAlive(cfg.KeepAlive); ok {
		d, err := parseKeepAlive(raw)
		if err != nil {
			return nil, err
		}
		req.KeepAlive = &d
	}

	return req, nil
}

// toOllamaMessages maps the conversation, validating images along the way.
func toOllamaMessages(messages []*commonv1.Message, cfg model.Config, o *Ollama) ([]ollama.Message, error) {
	validate := cfg.ShouldValidateImages()

	// One capability lookup covers the whole request rather than one per
	// message: every message targets the same model.
	var caps Capabilities
	if validate && hasImages(messages) {
		caps = o.Capabilities(context.Background(), cfg.Name)
		if caps.Known && !caps.Vision {
			return nil, &VisionError{
				Index:  -1,
				Reason: "model_not_vision",
				Detail: fmt.Sprintf("model %q does not accept image input", cfg.Name),
			}
		}
	}

	out := make([]ollama.Message, len(messages))
	for i, msg := range messages {
		imgs := msg.GetImages()
		if len(imgs) > 0 {
			if err := ValidateImages(i, imgs); err != nil {
				return nil, err
			}
		}
		out[i] = ollama.Message{
			Role:      msg.GetRole(),
			Content:   msg.GetContent(),
			Thinking:  msg.GetThinking(),
			Images:    toOllamaImages(imgs),
			ToolCalls: toOllamaToolCalls(msg.GetToolCalls()),
			ToolName:  msg.GetToolName(),
		}
	}
	return out, nil
}

// thinkValue resolves the reasoning control into the value Ollama expects.
// It returns false when no control should be sent, leaving the model default
// in place.
//
// The legacy Thinking bool is honoured when the tri-state mode is Auto, so a
// Config built directly (not via model.FromProto) still behaves as its
// Thinking field says.
func thinkValue(cfg model.Config) (any, bool) {
	switch cfg.ThinkingMode {
	case model.ThinkingOn:
		// A level is only meaningful for models that support one, and Ollama
		// rejects a string for models that do not, so a level is sent alone.
		switch cfg.ThinkingLevel {
		case model.ThinkingLevelLow, model.ThinkingLevelMedium, model.ThinkingLevelHigh:
			return cfg.ThinkingLevel, true
		}
		return true, true
	case model.ThinkingOff:
		// Explicit false: this is what suppresses reasoning on models that
		// think by default.
		return false, true
	default:
		// Auto with the legacy bool set still expresses an intent.
		if cfg.Thinking {
			return true, true
		}
		return nil, false
	}
}

// toOllamaTools converts tool declarations. A malformed schema is skipped
// rather than failing the whole call: the model would simply not see it, and
// the remaining tools stay usable.
func toOllamaTools(tools []model.Tool) ollama.Tools {
	if len(tools) == 0 {
		return nil
	}
	out := make(ollama.Tools, 0, len(tools))
	for _, t := range tools {
		var fn ollama.ToolFunction
		fn.Name = t.Name
		fn.Description = t.Description
		if schema := strings.TrimSpace(t.Parameters); schema != "" {
			// A schema that does not decode still yields a usable function
			// with no parameters, so fall back rather than dropping the tool.
			if err := json.Unmarshal([]byte(schema), &fn.Parameters); err != nil {
				fn.Parameters = ollama.ToolFunction{}.Parameters
			}
		}
		out = append(out, ollama.Tool{Type: "function", Function: fn})
	}
	if len(out) == 0 {
		return nil
	}
	return out
}

// parseKeepAlive converts a keep_alive hint into Ollama's duration. It
// accepts duration strings ("5m", "30s", "1h"), plain nanosecond counts, and
// the -1 "keep forever" sentinel.
func parseKeepAlive(raw string) (ollama.Duration, error) {
	var d ollama.Duration
	if err := d.UnmarshalJSON([]byte(`"` + raw + `"`)); err != nil {
		// Fall back to a bare number, which Ollama also accepts.
		if err := d.UnmarshalJSON([]byte(raw)); err != nil {
			return d, fmt.Errorf("invalid keep_alive %q: %w", raw, err)
		}
	}
	return d, nil
}

// keepAlive reports whether a keep_alive hint was supplied.
func keepAlive(raw string) (string, bool) {
	if raw == "" {
		return "", false
	}
	return raw, true
}

// hasImages reports whether any message carries an image attachment.
func hasImages(messages []*commonv1.Message) bool {
	for _, m := range messages {
		if len(m.GetImages()) > 0 {
			return true
		}
	}
	return false
}

// Embed returns one dense vector per input text using the configured
// embedding model (Ollama /api/embed).
func (o *Ollama) Embed(ctx context.Context, texts []string, cfg model.Config) ([][]float32, error) {
	req := &ollama.EmbedRequest{
		Model: cfg.Name,
		Input: texts,
		Options: model.OptionsForOllama(cfg.Options),
	}
	if raw, ok := keepAlive(cfg.KeepAlive); ok {
		d, err := parseKeepAlive(raw)
		if err != nil {
			return nil, err
		}
		req.KeepAlive = &d
	}

	ctx, cancel := o.withTimeout(ctx)
	defer cancel()

	resp, err := o.client.Embed(ctx, req)
	if err != nil {
		return nil, ClassifyError(err)
	}
	return resp.Embeddings, nil
}

// Unload evicts models from provider memory, freeing VRAM. An empty name
// list unloads everything, which is Ollama's own convention for "0".
func (o *Ollama) Unload(ctx context.Context, names []string) (int, error) {
	loaded, err := o.client.ListRunning(ctx)
	if err != nil {
		return 0, ClassifyError(err)
	}
	if len(loaded.Models) == 0 {
		return 0, nil
	}

	want := make(map[string]struct{}, len(names))
	for _, n := range names {
		want[n] = struct{}{}
	}

	var unloaded int
	for _, m := range loaded.Models {
		if len(want) > 0 {
			if _, ok := want[m.Name]; !ok {
				continue
			}
		}
		// A zero keep_alive tells Ollama to evict the model after the
		// request; an empty prompt makes that request a no-op beyond the
		// unload itself.
		zero := ollama.Duration{Duration: 0}
		if err := o.client.Generate(ctx, &ollama.GenerateRequest{
			Model:     m.Name,
			KeepAlive: &zero,
			Prompt:    "",
		}, func(ollama.GenerateResponse) error { return nil }); err != nil {
			return unloaded, ClassifyError(err)
		}
		o.caps.invalidate(m.Name)
		unloaded++
	}
	return unloaded, nil
}

// toOllamaImages converts raw attachment bytes into Ollama's image type.
// Ollama base64-encodes them on the wire, so the payload grows ~33%.
func toOllamaImages(in [][]byte) []ollama.ImageData {
	if len(in) == 0 {
		return nil
	}
	images := make([]ollama.ImageData, len(in))
	for i, img := range in {
		images[i] = ollama.ImageData(img)
	}
	return images
}

// toOllamaToolCalls replays tool calls recorded in the conversation history.
// Ollama stores arguments as a decoded map, so they are re-encoded here.
func toOllamaToolCalls(in []*commonv1.ToolCall) []ollama.ToolCall {
	if len(in) == 0 {
		return nil
	}
	calls := make([]ollama.ToolCall, len(in))
	for i, tc := range in {
		var args ollama.ToolCallFunctionArguments
		if err := json.Unmarshal([]byte(tc.GetArguments()), &args); err != nil || args == nil {
			args = ollama.ToolCallFunctionArguments{}
		}
		calls[i].Function.Name = tc.GetName()
		calls[i].Function.Arguments = args
	}
	return calls
}

// fromOllamaToolCalls converts tool calls the model requested into the
// shared proto shape, re-encoding the decoded argument map as JSON.
func fromOllamaToolCalls(in []ollama.ToolCall) []*commonv1.ToolCall {
	if len(in) == 0 {
		return nil
	}
	out := make([]*commonv1.ToolCall, 0, len(in))
	for _, tc := range in {
		args := "{}"
		if raw, err := json.Marshal(tc.Function.Arguments); err == nil && len(raw) > 0 {
			args = string(raw)
		}
		out = append(out, &commonv1.ToolCall{
			Name:      tc.Function.Name,
			Arguments: args,
		})
	}
	return out
}

// ClassifyError turns a provider error into a richer error that callers can
// branch on, so a missing model is distinguishable from a dead server.
func ClassifyError(err error) error {
	if err == nil {
		return nil
	}

	var statusErr ollama.StatusError
	if errors.As(err, &statusErr) {
		return &ProviderError{
			Code:     statusErr.StatusCode,
			Message:  statusErr.ErrorMessage,
			Provider: model.ProviderOllama,
			Cause:    err,
		}
	}

	var netErr net.Error
	if errors.As(err, &netErr) {
		return &ProviderError{
			Message:     err.Error(),
			Provider:    model.ProviderOllama,
			Unreachable: true,
			Cause:       err,
		}
	}

	return err
}

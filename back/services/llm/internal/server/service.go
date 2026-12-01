// Package server implements the aurora.llm.v1.LLMService gRPC surface.
package server

import (
	"context"
	"strings"
	"time"

	"github.com/mohammedaouamri5/aurora-llm/internal/llm"
	"github.com/mohammedaouamri5/aurora-llm/internal/model"
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"
)

const titlePrompt = "You create concise chat titles. Reply with only the title, no quotes or punctuation, 5 words or fewer."

// studioListTimeout bounds the LM Studio model probe so a dead server cannot
// delay the model picker.
const studioListTimeout = 2 * time.Second

// Service implements aurora.llm.v1.LLMService.
type Service struct {
	llmv1.UnimplementedLLMServiceServer
	ollama *llm.Ollama
	studio *llm.Studio
}

// NewService wires the Ollama + LM Studio adapters into the gRPC handler.
func NewService(ollama *llm.Ollama, studio *llm.Studio) *Service {
	return &Service{ollama: ollama, studio: studio}
}

// Chat routes the request to the provider selected by the model config and
// returns the completion, including reasoning text, requested tool calls and
// token usage.
func (s *Service) Chat(ctx context.Context, req *llmv1.ChatRequest) (*llmv1.ChatResponse, error) {
	if len(req.GetMessages()) == 0 {
		return nil, status.Error(codes.InvalidArgument, "at least one message is required")
	}
	cfg := model.FromProto(req.GetModelConfig(), model.DefaultChat)
	result, err := llm.New(s.ollama, s.studio, cfg).Chat(ctx, req.GetMessages(), cfg)
	if err != nil {
		return nil, llm.GRPCStatus(err, "LLM provider error")
	}
	return &llmv1.ChatResponse{
		Content:   result.Content,
		Thinking:  result.Thinking,
		ToolCalls: result.ToolCalls,
		Done:      true,
		Usage:     usageToProto(result.Usage),
		Model:     result.Model,
	}, nil
}

// ChatStream streams a completion. Each event carries an incremental slice of
// content and/or thinking text; the terminal event sets done and reports
// usage along with any tool calls the model requested.
//
// A client that cancels the stream stops generation immediately, so it stops
// paying for tokens it will never read.
func (s *Service) ChatStream(req *llmv1.ChatStreamRequest, stream llmv1.LLMService_ChatStreamServer) error {
	if len(req.GetMessages()) == 0 {
		return status.Error(codes.InvalidArgument, "at least one message is required")
	}

	cfg := model.FromProto(req.GetModelConfig(), model.DefaultChat)
	provider := llm.New(s.ollama, s.studio, cfg)

	if !provider.StreamSupported() {
		// Fall back to a single event rather than failing, so a caller
		// streaming against a non-streaming provider still gets its answer.
		result, err := provider.Chat(stream.Context(), req.GetMessages(), cfg)
		if err != nil {
			return llm.GRPCStatus(err, "LLM provider error")
		}
		return stream.Send(&llmv1.ChatStreamResponse{
			Content:   result.Content,
			Thinking:  result.Thinking,
			ToolCalls: result.ToolCalls,
			Done:      true,
			Usage:     usageToProto(result.Usage),
			Model:     result.Model,
		})
	}

	var toolCalls []*commonv1.ToolCall
	err := provider.ChatStream(stream.Context(), req.GetMessages(), cfg, func(ev llm.StreamEvent) error {
		// Ollama emits tool calls on the terminal event; accumulate them so
		// they ride along with the done chunk.
		toolCalls = append(toolCalls, ev.ToolCalls...)

		resp := &llmv1.ChatStreamResponse{
			Content:  ev.Content,
			Thinking: ev.Thinking,
			Model:    ev.Model,
		}
		if ev.Done {
			resp.Done = true
			resp.ToolCalls = toolCalls
			resp.Usage = usageToProto(ev.Usage)
		}
		return stream.Send(resp)
	})
	if err != nil {
		return llm.GRPCStatus(err, "LLM stream error")
	}
	return nil
}

// GenerateTitle ports the prompt + cleanTitle behavior of
// logic/conversations.go MakeTitle (the DB + WS side lives in the
// conversation service). The model config picks the provider + model.
func (s *Service) GenerateTitle(ctx context.Context, req *llmv1.GenerateTitleRequest) (*llmv1.GenerateTitleResponse, error) {
	if len(req.GetMessages()) == 0 {
		return nil, status.Error(codes.InvalidArgument, "at least one message is required")
	}

	var userMessages []*commonv1.Message
	for _, m := range req.GetMessages() {
		if m.GetRole() == "user" {
			userMessages = append(userMessages, m)
		}
	}
	if len(userMessages) == 0 {
		return nil, status.Error(codes.InvalidArgument, "at least one user message is required to generate a title")
	}

	titleMessages := make([]*commonv1.Message, 0, len(userMessages)+2)
	titleMessages = append(titleMessages, &commonv1.Message{Role: "system", Content: titlePrompt})
	titleMessages = append(titleMessages, userMessages...)
	titleMessages = append(titleMessages, &commonv1.Message{Role: "user", Content: "Title for this conversation:"})

	cfg := model.FromProto(req.GetModelConfig(), model.DefaultTitle)
	var result llm.Result
	result, err := llm.New(s.ollama, s.studio, cfg).Chat(ctx, titleMessages, cfg)

	title := ""
	if err == nil {
		title = cleanTitle(result.Content)
	}
	if title == "" || title == "Error" {
		title = cleanTitle(userMessages[0].GetContent())
	}
	return &llmv1.GenerateTitleResponse{Title: title}, nil
}

// Embed produces dense embedding vectors for the requested texts. Embeddings
// always go through Ollama; the model is model.DefaultEmbed unless overridden.
func (s *Service) Embed(ctx context.Context, req *llmv1.EmbedRequest) (*llmv1.EmbedResponse, error) {
	if len(req.GetTexts()) == 0 {
		return nil, status.Error(codes.InvalidArgument, "at least one text is required")
	}
	cfg := model.FromProto(req.GetModelConfig(), model.DefaultEmbed)
	vectors, err := s.ollama.Embed(ctx, req.GetTexts(), cfg)
	if err != nil {
		return nil, llm.GRPCStatus(err, "embedding provider error")
	}
	resp := &llmv1.EmbedResponse{Vectors: make([]*llmv1.Vector, len(vectors))}
	for i, v := range vectors {
		resp.Vectors[i] = &llmv1.Vector{Values: v}
	}
	return resp, nil
}

// ListModels returns every model available on each provider. A provider that
// is down is skipped (its models are just absent) so a dead LM Studio cannot
// break the picker for Ollama models.
//
// Capability detection is opt-in per request: it costs one extra round trip
// per model, so a caller that only needs names leaves it off.
func (s *Service) ListModels(ctx context.Context, req *llmv1.ListModelsRequest) (*llmv1.ListModelsResponse, error) {
	var models []*llmv1.ModelInfo

	if s.ollama != nil {
		if ms, err := s.ollama.ListModels(ctx, req.GetIncludeCapabilities()); err == nil {
			models = append(models, ms...)
		}
	}

	if s.studio != nil {
		sctx, cancel := context.WithTimeout(ctx, studioListTimeout)
		defer cancel()
		if ms, err := s.studio.ListModels(sctx); err == nil {
			models = append(models, ms...)
		}
	}

	return &llmv1.ListModelsResponse{Models: models}, nil
}

// ShowModel reports one model's capabilities, so a client can tell whether it
// accepts images, honours a reasoning control or supports tool calling
// without trial and error.
func (s *Service) ShowModel(ctx context.Context, req *llmv1.ShowModelRequest) (*llmv1.ShowModelResponse, error) {
	name := strings.TrimSpace(req.GetName())
	if name == "" {
		return nil, status.Error(codes.InvalidArgument, "model name is required")
	}
	provider := req.GetProvider()
	if provider == "" {
		provider = model.ProviderOllama
	}
	if provider != model.ProviderOllama {
		return nil, status.Errorf(codes.Unimplemented,
			"capability reporting is not available for provider %q", provider)
	}
	if s.ollama == nil {
		return nil, status.Error(codes.Unavailable, "ollama provider is not configured")
	}

	resp, err := s.ollama.ShowModel(ctx, name)
	if err != nil {
		return nil, llm.GRPCStatus(err, "show model error")
	}
	return resp, nil
}

// Unload evicts models from provider memory, freeing VRAM without deleting
// them. This is how the gateway releases a model the user is done with.
func (s *Service) Unload(ctx context.Context, req *llmv1.UnloadRequest) (*llmv1.UnloadResponse, error) {
	if s.ollama == nil {
		return nil, status.Error(codes.Unavailable, "ollama provider is not configured")
	}
	n, err := s.ollama.Unload(ctx, req.GetModels())
	if err != nil {
		return nil, llm.GRPCStatus(err, "unload error")
	}
	return &llmv1.UnloadResponse{Unloaded: int32(n)}, nil
}

// usageToProto converts adapter usage onto the wire.
func usageToProto(u llm.Usage) *llmv1.Usage {
	return &llmv1.Usage{
		PromptTokens:         int32(u.PromptTokens),
		CompletionTokens:     int32(u.CompletionTokens),
		TotalTokens:          int32(u.TotalTokens),
		TokensPerSecond:      u.TokensPerSecond,
		LoadDurationNs:       u.LoadDuration,
		PromptEvalDurationNs: u.PromptEvalDuration,
		EvalDurationNs:       u.EvalDuration,
		TotalDurationNs:      u.TotalDuration,
		ContextLength:        int32(u.ContextLength),
		DoneReason:           u.DoneReason,
	}
}

// cleanTitle ports logic/conversations.go func cleanTitle byte-for-byte.
func cleanTitle(raw string) string {
	title := strings.TrimSpace(raw)
	title = strings.TrimPrefix(title, "Title:")
	title = strings.Trim(title, "\"\u201c\u201d'\n\r\t -—")
	title = strings.TrimSpace(title)

	runes := []rune(title)
	if len(runes) > 40 {
		title = string(runes[:40])
	}
	return strings.TrimSpace(title)
}

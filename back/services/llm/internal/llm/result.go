package llm

import (
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	ollama "github.com/ollama/ollama/api"
)

// Result is what every provider returns for a completed generation: the
// answer text, any reasoning text, and the tool calls the model wants.
type Result struct {
	Content  string
	Thinking string
	// ToolCalls are the calls the model requested. Empty for providers or
	// models that cannot call tools.
	ToolCalls []*commonv1.ToolCall
	// Usage reports token accounting and timing.
	Usage Usage
	// Model is the model that served the request.
	Model string
}

// StreamEvent is one event of a streaming generation. Content and Thinking
// carry incremental text; Done marks the terminal event, which also carries
// the accumulated tool calls and final usage.
type StreamEvent struct {
	Content   string
	Thinking  string
	ToolCalls []*commonv1.ToolCall
	Done      bool
	Usage     Usage
	Model     string
}

// Usage is provider-independent token accounting for one generation.
type Usage struct {
	// PromptTokens is the number of tokens consumed by the input.
	PromptTokens int
	// CompletionTokens is the number of tokens generated.
	CompletionTokens int
	// TotalTokens is PromptTokens + CompletionTokens.
	TotalTokens int
	// TokensPerSecond is the generation rate, 0 when unreported.
	TokensPerSecond float64
	// LoadDuration is how long the provider spent loading the model.
	LoadDuration int64
	// PromptEvalDuration is how long the input was processed.
	PromptEvalDuration int64
	// EvalDuration is how long generation took.
	EvalDuration int64
	// TotalDuration is the end-to-end request time.
	TotalDuration int64
	// ContextLength is the context window the model was loaded with.
	ContextLength int
	// DoneReason explains why generation stopped ("stop", "length", ...).
	DoneReason string
}

// usageFromOllama converts Ollama's metrics block. Ollama reports durations
// in nanoseconds and omits the token counts for non-final chunks, so zero is
// a normal value here.
func usageFromOllama(resp ollama.ChatResponse) Usage {
	u := Usage{
		PromptTokens:      resp.PromptEvalCount,
		CompletionTokens:  resp.EvalCount,
		TotalTokens:       resp.PromptEvalCount + resp.EvalCount,
		LoadDuration:      resp.LoadDuration.Nanoseconds(),
		PromptEvalDuration: resp.PromptEvalDuration.Nanoseconds(),
		EvalDuration:      resp.EvalDuration.Nanoseconds(),
		TotalDuration:     resp.TotalDuration.Nanoseconds(),
		DoneReason:        resp.DoneReason,
	}
	// Ollama reports the total eval duration, so dividing the token count by
	// it yields the generation rate. Guard against a zero denominator.
	if d := resp.EvalDuration.Nanoseconds(); d > 0 && resp.EvalCount > 0 {
		u.TokensPerSecond = float64(resp.EvalCount) / (float64(d) / 1e9)
	}
	return u
}

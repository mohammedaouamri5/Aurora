// Package model converts the proto ModelConfig into the per-provider
// settings used by the LLM adapters.
package model

import (
	"strings"

	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
)

const (
	ProviderOllama = "ollama"
	ProviderStudio = "studio"
)

// Reasoning effort levels accepted by models that support graded thinking.
const (
	ThinkingLevelLow    = "low"
	ThinkingLevelMedium = "medium"
	ThinkingLevelHigh   = "high"
)

// Thinking is the resolved tri-state reasoning control for one call. Auto
// leaves the decision to the model, leaving Think nil on the wire.
type Thinking int

const (
	// ThinkingAuto sends no explicit control and inherits the model default.
	ThinkingAuto Thinking = iota
	// ThinkingOn forces reasoning on.
	ThinkingOn
	// ThinkingOff forces reasoning off, overriding models that think by default.
	ThinkingOff
)

// Config is the resolved per-call model configuration. It is the standalone
// port of the monolith's models.ModelConfig plus a provider routing hint and
// the gateway's reasoning, tool and residency controls.
type Config struct {
	Name        string
	Temperature float32
	MaxTokens   int
	Thinking    bool
	Options     map[string]string
	Provider    string

	// Thinking is the resolved tri-state reasoning control. It takes
	// precedence over the legacy Thinking bool.
	ThinkingMode Thinking
	// ThinkingLevel is the reasoning effort ("low"/"medium"/"high") for
	// models that support graded thinking. Empty means the model default.
	ThinkingLevel string
	// Tools are the callable functions advertised to the model.
	Tools []Tool
	// KeepAlive is the provider-side model residency hint, e.g. "5m".
	// Empty leaves the provider default in place.
	KeepAlive string
	// ValidateImages rejects images a model is known not to accept. Callers
	// that never set it (including the zero Config) still validate; use
	// ShouldValidateImages rather than reading this field directly.
	ValidateImages bool
	// ImagesUnchecked opts out of image capability checks.
	ImagesUnchecked bool
}

// Tool is a callable function offered to the model.
type Tool struct {
	Name        string
	Description string
	// Parameters is a raw JSON Schema object for the arguments.
	Parameters string
}

// Defaults mirror constant.DefaultUserConfig from the monolith.
//
// Two of those original values are deliberately not carried over. They were
// never actually sent to the provider (the whole options map used to be
// dropped on the floor), so nobody had ever seen their effect. Now that the
// options are plumbed through, honouring them literally would be a
// regression against the behaviour that shipped:
//
//   - num_ctx: 1024 is *below* Ollama's own 2048 default, so wiring it up
//     would shrink the context window rather than enlarge it.
//   - num_predict: 25 looks like it was copied from the title generator. It
//     would cap every chat reply at 25 tokens, and because an explicit
//     option outranks MaxTokens it would silently defeat the 400-token
//     budget sitting right next to it.
//
// MaxTokens is therefore left as the single source of truth for the
// generation budget, and num_thread is dropped so Ollama keeps sizing the
// thread pool to the actual machine.
var (
	// DefaultChat mirrors MainChatter: Ollama, gemma4:12b.
	DefaultChat = Config{
		Name:        "gemma4:12b",
		Temperature: 0.8,
		MaxTokens:   400,
		Thinking:    true,
		Provider:    ProviderOllama,
		Options: map[string]string{
			"temperature":    "0.7",
			"num_ctx":        "8192",
			"top_p":          "0.9",
			"repeat_penalty": "1.1",
		},
	}

	// DefaultTitle mirrors TitelGenerator: Ollama, gemma3:270m.
	DefaultTitle = Config{
		Name:        "gemma3:270m",
		Temperature: 0.6,
		MaxTokens:   16,
		Provider:    ProviderOllama,
		Options: map[string]string{
			"temperature":    "0.7",
			"num_ctx":        "2048",
			"top_p":          "0.9",
			"repeat_penalty": "2.1",
		},
	}

	// DefaultEmbed is the embedding model used for memory + file vectors.
	// Overridable through EMBED_MODEL; embeddings always go through Ollama.
	DefaultEmbed = Config{
		Name:     "nomic-embed-text",
		Provider: ProviderOllama,
	}
)

// FromProto resolves a request's ModelConfig. A nil/absent config falls back
// to the given defaults; a present config is used verbatim, with the provider
// and the reasoning controls normalized.
func FromProto(c *llmv1.ModelConfig, fallback Config) Config {
	if c == nil {
		return fallback
	}
	cfg := Config{
		Name:           c.GetName(),
		Temperature:    c.GetTemperature(),
		MaxTokens:      int(c.GetMaxTokens()),
		Thinking:       c.GetThinking(),
		Options:        c.GetOptions(),
		Provider:       c.GetOptions()[providerOption],
		ThinkingLevel:  strings.ToLower(strings.TrimSpace(c.GetThinkingLevel())),
		KeepAlive:      c.GetKeepAlive(),
		ValidateImages: true,
	}
	if cfg.Provider != ProviderOllama && cfg.Provider != ProviderStudio {
		cfg.Provider = ProviderOllama
	}
	cfg.ThinkingMode = thinkingModeFromProto(c)

	for _, t := range c.GetTools() {
		if name := strings.TrimSpace(t.GetName()); name != "" {
			cfg.Tools = append(cfg.Tools, Tool{
				Name:        name,
				Description: t.GetDescription(),
				Parameters:  t.GetParameters(),
			})
		}
	}
	return cfg
}

// thinkingModeFromProto resolves the tri-state control. An explicit
// ThinkingMode wins; otherwise the legacy bool decides, so older clients
// keep their behaviour.
func thinkingModeFromProto(c *llmv1.ModelConfig) Thinking {
	switch c.GetThinkingMode() {
	case llmv1.ThinkingMode_THINKING_MODE_ENABLED:
		return ThinkingOn
	case llmv1.ThinkingMode_THINKING_MODE_DISABLED:
		return ThinkingOff
	case llmv1.ThinkingMode_THINKING_MODE_AUTO:
		return ThinkingAuto
	default:
		if c.GetThinking() {
			return ThinkingOn
		}
		return ThinkingAuto
	}
}

// ShouldValidateImages reports whether image capability checks apply. Absent
// configuration means "validate", which is the safe default.
func (c Config) ShouldValidateImages() bool {
	return !c.ImagesUnchecked
}

const providerOption = "provider"

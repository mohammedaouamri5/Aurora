// Package llm adapters the Ollama and LM Studio backends behind one interface.
package llm

import (
	"context"

	"github.com/mohammedaouamri5/aurora-llm/internal/model"
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
)

// Provider turns messages + model config into a text completion.
type Provider interface {
	Chat(ctx context.Context, messages []*commonv1.Message, cfg model.Config) (Result, error)
	// ChatStream is optional: a provider that cannot stream reports false
	// from StreamSupported and the caller falls back to Chat.
	ChatStream(ctx context.Context, messages []*commonv1.Message, cfg model.Config, onEvent func(StreamEvent) error) error
	// StreamSupported reports whether ChatStream is implemented.
	StreamSupported() bool
}

// New returns the Provider selected by cfg.Provider, defaulting to Ollama.
func New(ollama *Ollama, studio *Studio, cfg model.Config) Provider {
	if cfg.Provider == model.ProviderStudio {
		return studio
	}
	return ollama
}

// Ollama implements Provider.
var _ Provider = (*Ollama)(nil)

// Studio implements Provider.
var _ Provider = (*Studio)(nil)

// StreamSupported reports that Ollama can stream.
func (o *Ollama) StreamSupported() bool { return true }

// StreamSupported reports that LM Studio does not stream through this
// adapter yet; callers fall back to the unary path.
func (s *Studio) StreamSupported() bool { return false }

// ChatStream satisfies Provider for Studio by refusing, so a caller can
// detect the limitation instead of silently losing tokens.
func (s *Studio) ChatStream(ctx context.Context, messages []*commonv1.Message, cfg model.Config, onEvent func(StreamEvent) error) error {
	return &UnsupportedError{Provider: model.ProviderStudio, Feature: "streaming"}
}

// UnsupportedError reports a provider capability the adapter does not have.
type UnsupportedError struct {
	Provider string
	Feature  string
}

func (e *UnsupportedError) Error() string {
	return e.Provider + " provider does not support " + e.Feature
}

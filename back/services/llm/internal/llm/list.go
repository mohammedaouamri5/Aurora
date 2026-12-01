package llm

import (
	"context"
	"encoding/json"
	"fmt"
	"io"
	"net/http"

	"github.com/mohammedaouamri5/aurora-llm/internal/model"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	ollama "github.com/ollama/ollama/api"
)

// ListModels returns the models the Ollama server has pulled locally.
// Capability detection is opt-in because it costs one extra round trip per
// model, and the model picker does not need it on every render.
func (o *Ollama) ListModels(ctx context.Context, withCapabilities bool) ([]*llmv1.ModelInfo, error) {
	resp, err := o.client.List(ctx)
	if err != nil {
		return nil, ClassifyError(err)
	}

	out := make([]*llmv1.ModelInfo, 0, len(resp.Models))
	for _, m := range resp.Models {
		info := &llmv1.ModelInfo{
			Provider:      model.ProviderOllama,
			Name:          m.Name,
			ParameterSize: m.Details.ParameterSize,
			Family:        m.Details.Family,
			Quantization:  m.Details.QuantizationLevel,
			SizeBytes:     m.Size,
			ModifiedAt:    m.ModifiedAt.UTC().Format("2006-01-02T15:04:05Z"),
		}
		if withCapabilities {
			// Reuse the same cache ShowModel reads from, so listing and
			// inspecting do not each pay for their own lookup.
			caps := o.Capabilities(ctx, m.Name)
			applyCapabilities(info, caps)
		}
		out = append(out, info)
	}
	return out, nil
}

// ShowModel reports one model's capabilities in detail.
func (o *Ollama) ShowModel(ctx context.Context, name string) (*llmv1.ShowModelResponse, error) {
	caps := o.Capabilities(ctx, name)
	if !caps.Known {
		// Capabilities() swallows the underlying error, so re-query to tell a
		// missing model apart from a provider that cannot answer.
		if _, err := o.client.Show(ctx, &ollama.ShowRequest{Model: name}); err != nil {
			return nil, ClassifyError(err)
		}
	}

	info := &llmv1.ModelInfo{
		Provider:         model.ProviderOllama,
		Name:             name,
		Vision:           caps.Vision,
		Tools:            caps.Tools,
		Thinking:         caps.Thinking,
		Embedding:        caps.Embedding,
		ContextLength:    int32(caps.ContextLength),
		CapabilitiesKnown: caps.Known,
	}

	resp := &llmv1.ShowModelResponse{
		Info:         info,
		Capabilities: caps.Raw,
		HasProjector: caps.HasProjector,
	}

	// Report the live context window when the model happens to be loaded.
	if running, err := o.client.ListRunning(ctx); err == nil {
		for _, m := range running.Models {
			if m.Name == name {
				resp.Loaded = true
				resp.LoadedContextLength = int32(m.ContextLength)
				info.ContextLength = int32(m.ContextLength)
				break
			}
		}
	}
	return resp, nil
}

// applyCapabilities copies detected capabilities onto a ModelInfo.
func applyCapabilities(info *llmv1.ModelInfo, caps Capabilities) {
	info.Vision = caps.Vision
	info.Tools = caps.Tools
	info.Thinking = caps.Thinking
	info.Embedding = caps.Embedding
	info.ContextLength = int32(caps.ContextLength)
	info.CapabilitiesKnown = caps.Known
}

// studioModelList mirrors the OpenAI-compatible /v1/models payload served by
// LM Studio.
type studioModelList struct {
	Data []struct {
		ID string `json:"id"`
	} `json:"data"`
}

// ListModels returns the models the LM Studio server has loaded.
func (s *Studio) ListModels(ctx context.Context) ([]*llmv1.ModelInfo, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, s.baseURL+"/v1/models", nil)
	if err != nil {
		return nil, err
	}

	resp, err := s.client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()

	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("HTTP error %d", resp.StatusCode)
	}

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return nil, err
	}

	var list studioModelList
	if err := json.Unmarshal(body, &list); err != nil {
		return nil, err
	}

	out := make([]*llmv1.ModelInfo, 0, len(list.Data))
	for _, m := range list.Data {
		if m.ID == "" {
			continue
		}
		out = append(out, &llmv1.ModelInfo{
			Provider: model.ProviderStudio,
			Name:     m.ID,
			// LM Studio does not expose capabilities over /v1/models, so
			// they stay unknown rather than being guessed.
			CapabilitiesKnown: false,
		})
	}
	return out, nil
}

package llm

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"

	"github.com/mohammedaouamri5/aurora-llm/internal/model"
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
)

// Studio is the ported LLM()/Llm() adapter for an LM Studio-compatible
// OpenAI endpoint on LMSTUDIO_URL.
type Studio struct {
	baseURL string
	client  *http.Client
}

// NewStudio builds the adapter for the given base URL (e.g. from
// LMSTUDIO_URL); the zero value defaults to http://localhost:1234.
func NewStudio(baseURL string) *Studio {
	if baseURL == "" {
		baseURL = "http://localhost:1234"
	}
	return &Studio{baseURL: strings.TrimSuffix(baseURL, "/"), client: http.DefaultClient}
}

// Chat ports LLM.go LLM(): posts to /api/v0/chat/completions and returns the
// first choice's content. The nested response types (Usage, Stats, ModelInfo,
// Runtime) are decoded faithfully from the port.
func (s *Studio) Chat(ctx context.Context, messages []*commonv1.Message, cfg model.Config) (Result, error) {
	simple := make([]map[string]string, len(messages))
	for i, m := range messages {
		simple[i] = map[string]string{"role": m.GetRole(), "content": m.GetContent()}
	}

	requestBody, err := json.Marshal(map[string]interface{}{
		"model":       cfg.Name,
		"messages":    simple,
		"temperature": cfg.Temperature,
		"max_tokens":  cfg.MaxTokens,
		"stream":      false,
	})
	if err != nil {
		return Result{}, err
	}

	req, err := http.NewRequestWithContext(ctx, http.MethodPost, s.baseURL+"/api/v0/chat/completions", bytes.NewBuffer(requestBody))
	if err != nil {
		return Result{}, err
	}
	req.Header.Set("Content-Type", "application/json")

	resp, err := s.client.Do(req)
	if err != nil {
		return Result{}, err
	}
	defer resp.Body.Close()

	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return Result{}, err
	}

	if resp.StatusCode != http.StatusOK {
		return Result{}, fmt.Errorf("HTTP error %d: %s", resp.StatusCode, string(body))
	}

	var response studioResponse
	if err := json.Unmarshal(body, &response); err != nil {
		return Result{}, err
	}

	if len(response.Choices) == 0 {
		return Result{}, errors.New("no choices returned from LLM")
	}

	return Result{Content: response.Choices[0].Message.Content}, nil
}

type studioMessage struct {
	Role    string `json:"role"`
	Content string `json:"content"`
}

type studioUsage struct {
	PromptTokens     int `json:"prompt_tokens"`
	CompletionTokens int `json:"completion_tokens"`
	TotalTokens      int `json:"total_tokens"`
}

type studioStats struct {
	TokensPerSecond  float64 `json:"tokens_per_second"`
	TimeToFirstToken float64 `json:"time_to_first_token"`
	GenerationTime   float64 `json:"generation_time"`
	StopReason       string  `json:"stop_reason"`
}

type studioModelInfo struct {
	Arch          string `json:"arch"`
	Quant         string `json:"quant"`
	Format        string `json:"format"`
	ContextLength int    `json:"context_length"`
}

type studioRuntime struct {
	Name             string   `json:"name"`
	Version          string   `json:"version"`
	SupportedFormats []string `json:"supported_formats"`
}

type studioChoice struct {
	Index        int           `json:"index"`
	Logprobs     *string       `json:"logprobs"`
	FinishReason string        `json:"finish_reason"`
	Message      studioMessage `json:"message"`
}

type studioResponse struct {
	ID        string          `json:"id"`
	Object    string          `json:"object"`
	Created   int64           `json:"created"`
	Model     string          `json:"model"`
	Choices   []studioChoice  `json:"choices"`
	Usage     studioUsage     `json:"usage"`
	Stats     studioStats     `json:"stats"`
	ModelInfo studioModelInfo `json:"model_info"`
	Runtime   studioRuntime   `json:"runtime"`
}

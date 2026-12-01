package model

import (
	"fmt"
	"testing"

	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
)

// TestDefaultsDoNotFightThemselves guards the invariants that matter now that
// the options map actually reaches the provider. A default that contradicts
// itself is a silent quality regression rather than an error.
func TestDefaultsDoNotFightThemselves(t *testing.T) {
	for _, d := range []struct {
		name string
		cfg  Config
	}{
		{"chat", DefaultChat},
		{"title", DefaultTitle},
	} {
		t.Run(d.name, func(t *testing.T) {
			// An explicit num_predict outranks MaxTokens, so the two must
			// agree or the budget is decided by an invisible option.
			if pinned, ok := d.cfg.Options["num_predict"]; ok {
				t.Errorf("num_predict %q outranks MaxTokens %d; drop it so "+
					"MaxTokens stays the single source of truth", pinned, d.cfg.MaxTokens)
			}
			// Ollama's own context default is 2048; anything lower would
			// shrink the window now that the option is honoured.
			ctx := d.cfg.Options["num_ctx"]
			if ctx == "" {
				t.Fatal("num_ctx should be set explicitly")
			}
			var n int
			if _, err := fmt.Sscanf(ctx, "%d", &n); err != nil {
				t.Fatalf("num_ctx %q is not a number: %v", ctx, err)
			}
			if n < 2048 {
				t.Errorf("num_ctx = %d, which is below Ollama's 2048 default", n)
			}
			if d.cfg.MaxTokens <= 0 {
				t.Errorf("MaxTokens = %d, want a positive budget", d.cfg.MaxTokens)
			}
		})
	}
}

// TestDefaultsProduceSendableOptions covers the end-to-end conversion of the
// shipped defaults: every value must coerce to a JSON type Ollama accepts.
func TestDefaultsProduceSendableOptions(t *testing.T) {
	opts := OptionsForOllama(DefaultChat.Options)
	if opts == nil {
		t.Fatal("the chat defaults produced no options")
	}
	if opts["num_ctx"] != int64(8192) {
		t.Errorf("num_ctx = %#v, want the JSON number 8192", opts["num_ctx"])
	}
	if opts["temperature"] != int64(0) && opts["temperature"] != 0.7 {
		// "0.7" must arrive as a float, not the string "0.7".
		t.Errorf("temperature = %#v, want the JSON number 0.7", opts["temperature"])
	}
}

// TestThinkingModeResolution covers the tri-state reasoning control and the
// precedence of an explicit mode over the legacy bool.
func TestThinkingModeResolution(t *testing.T) {
	cases := []struct {
		name string
		cfg  *llmv1.ModelConfig
		want Thinking
	}{
		{"nothing set means auto", &llmv1.ModelConfig{}, ThinkingAuto},
		{"legacy bool true means on", &llmv1.ModelConfig{Thinking: true}, ThinkingOn},
		{"legacy bool false means auto", &llmv1.ModelConfig{Thinking: false}, ThinkingAuto},
		{
			"explicit enabled wins over false",
			&llmv1.ModelConfig{Thinking: false, ThinkingMode: llmv1.ThinkingMode_THINKING_MODE_ENABLED},
			ThinkingOn,
		},
		{
			"explicit disabled wins over true",
			&llmv1.ModelConfig{Thinking: true, ThinkingMode: llmv1.ThinkingMode_THINKING_MODE_DISABLED},
			ThinkingOff,
		},
		{
			"explicit auto defers to the model",
			&llmv1.ModelConfig{Thinking: true, ThinkingMode: llmv1.ThinkingMode_THINKING_MODE_AUTO},
			ThinkingAuto,
		},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			if got := FromProto(c.cfg, DefaultChat).ThinkingMode; got != c.want {
				t.Errorf("ThinkingMode = %v, want %v", got, c.want)
			}
		})
	}
}

// TestOptionsForOllama covers the string-to-JSON coercion that stops Ollama
// silently dropping options sent as strings.
func TestOptionsForOllama(t *testing.T) {
	got := OptionsForOllama(map[string]string{
		"num_ctx":        "4096",
		"top_p":          "0.95",
		"temperature":    "0",
		"seed":           "-1",
		"mirostat":       "true",
		"stop":           "END",
		"provider":       "ollama",
		"repeat_penalty": "1.15",
	})

	// Numbers must be JSON numbers, not strings, or Ollama ignores them.
	for key, want := range map[string]float64{
		"num_ctx": 4096, "top_p": 0.95, "temperature": 0, "seed": -1, "repeat_penalty": 1.15,
	} {
		v, ok := got[key].(int64)
		if ok {
			if float64(v) != want {
				t.Errorf("%s = %v, want %v", key, v, want)
			}
			continue
		}
		vf, ok := got[key].(float64)
		if !ok {
			t.Errorf("%s = %#v, want a number", key, got[key])
			continue
		}
		if vf != want {
			t.Errorf("%s = %v, want %v", key, vf, want)
		}
	}

	if got["mirostat"] != true {
		t.Errorf("mirostat = %#v, want true", got["mirostat"])
	}
	if got["stop"] != "END" {
		t.Errorf("stop = %#v, want the string END", got["stop"])
	}
	// "0" must not be coerced to false: it is a number in Ollama's API.
	if _, isBool := got["temperature"].(bool); isBool {
		t.Error(`"0" must not be coerced to a boolean`)
	}
	if _, present := got["provider"]; present {
		t.Error("provider hint should be dropped from model options")
	}
}

func TestOptionsForOllamaEmpty(t *testing.T) {
	if got := OptionsForOllama(nil); got != nil {
		t.Errorf("nil options should stay nil, got %#v", got)
	}
	// A map holding only the provider hint yields nothing to send.
	if got := OptionsForOllama(map[string]string{"provider": "ollama"}); got != nil {
		t.Errorf("provider-only options should be nil, got %#v", got)
	}
}

// TestFromProtoToolsAndFlags covers the tool and image-validation plumbing.
func TestFromProtoToolsAndFlags(t *testing.T) {
	cfg := FromProto(&llmv1.ModelConfig{
		Name:        "qwen3:8b",
		Thinking:    true,
		ThinkingMode: llmv1.ThinkingMode_THINKING_MODE_ENABLED,
		ThinkingLevel: "HIGH",
		KeepAlive:    "10m",
		Tools: []*llmv1.Tool{
			{Name: "search", Description: "Search", Parameters: `{"type":"object"}`},
			{Name: "  ", Description: "dropped: blank name"},
		},
	}, DefaultChat)

	if cfg.ThinkingLevel != "high" {
		t.Errorf("thinking level = %q, want normalized to lowercase", cfg.ThinkingLevel)
	}
	if cfg.KeepAlive != "10m" {
		t.Errorf("keep alive = %q, want 10m", cfg.KeepAlive)
	}
	if len(cfg.Tools) != 1 {
		t.Fatalf("expected the blank-named tool to be dropped, got %d", len(cfg.Tools))
	}
	if cfg.Tools[0].Name != "search" {
		t.Errorf("tool name = %q", cfg.Tools[0].Name)
	}
	// Image validation defaults to on.
	if !cfg.ShouldValidateImages() {
		t.Error("image validation should default to enabled")
	}
	if !FromProto(nil, DefaultChat).ShouldValidateImages() {
		t.Error("a defaulted config should still validate images")
	}
}

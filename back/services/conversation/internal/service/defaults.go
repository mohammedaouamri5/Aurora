package service

import (
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
)

// Monolith constants moved here (constant/constants.go).
const (
	DefaultAssistantID = "18d1b57a-d4cd-4d50-879d-b9a3a6754bdc"
	NewChatTitle       = "New Chat"
)

// defaultSystemPrompt matches the SystemPrompt seeded for the default
// assistant in shared/schema/001_users.sql, so the [system] message the
// service stores matches what the frontend expects.
const defaultSystemPrompt = `You are a Speech-to-Speech assistant:
- Whisper for STT (speech-to-text)
- Mistral as the LLM
- Kokoro for TTS (text-to-speech)

Your job is to give direct, unfiltered, and brutally honest responses. Avoid politeness, sugarcoating, and unnecessary words. Be specific, straight to the point, and use the fewest words possible.`

// Default LLM model configs, moved from constant.DefaultUserConfig.
var (
	// MainChatter mirrors DefaultUserConfig.MainChatter.
	MainChatter = &llmv1.ModelConfig{
		Name:        "qwen3:0.6b",
		Temperature: 0.8,
		MaxTokens:   400,
		Thinking:    true,
		Options: map[string]string{
			"temperature":    "0.7",
			"num_ctx":        "1024",
			"num_predict":    "25",
			"top_p":          "0.9",
			"repeat_penalty": "1.1",
			"num_thread":     "8",
		},
	}

	// TitelGenerator mirrors DefaultUserConfig.TitelGenerator.
	TitelGenerator = &llmv1.ModelConfig{
		Name:        "qwen3:0.6b",
		Temperature: 0.6,
		MaxTokens:   10,
		Options: map[string]string{
			"temperature":    "0.7",
			"num_ctx":        "1024",
			"num_predict":    "5",
			"top_p":          "0.9",
			"repeat_penalty": "2.1",
			"num_thread":     "8",
		},
	}
)

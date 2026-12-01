package main

import (
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
)

// protoUsage builds a usage block for conversion tests.
func protoUsage(prompt, completion int32, rate float64, reason string) *llmv1.Usage {
	return &llmv1.Usage{
		PromptTokens:     prompt,
		CompletionTokens: completion,
		TotalTokens:      prompt + completion,
		TokensPerSecond:  rate,
		DoneReason:       reason,
	}
}

// protoModelInfo builds a ModelInfo for conversion tests.
func protoModelInfo(name string, vision, tools, thinking bool, ctxLen int32) *llmv1.ModelInfo {
	return &llmv1.ModelInfo{
		Provider:          "ollama",
		Name:              name,
		Vision:            vision,
		Tools:             tools,
		Thinking:          thinking,
		ContextLength:     ctxLen,
		CapabilitiesKnown: true,
	}
}

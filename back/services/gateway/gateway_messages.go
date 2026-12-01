package main

import (
	"net/http"

	"github.com/go-chi/chi/v5"

	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
)

// handleGetMessages forwards GET /api/v1/conversations/{id}/messages to
// ConversationService. The response is `{messages: [...]}`.
func (gw *Gateway) handleGetMessages(w http.ResponseWriter, r *http.Request) {
	conversationID := chi.URLParam(r, "id")
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	resp, err := gw.cli.Conversation.GetMessages(gw.outgoingCtx(r.Context()),
		&conversationv1.GetMessagesRequest{
			ConversationId: conversationID,
			UserId:         userID,
		})
	if err != nil {
		writeErr(w, err)
		return
	}

	messages := make([]Message, 0, len(resp.GetMessages()))
	for _, m := range resp.GetMessages() {
		messages = append(messages, MessageFromProto(m))
	}

	writeJSON(w, http.StatusOK, map[string]any{"messages": messages})
}

// handleSendMessage forwards POST /api/v1/conversations/{id}/messages to
// ConversationService.
func (gw *Gateway) handleSendMessage(w http.ResponseWriter, r *http.Request) {
	conversationID := chi.URLParam(r, "id")
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	var body struct {
		Text string `json:"text"`
	}
	if err := decodeJSON(r, &body); err != nil || body.Text == "" {
		writePlain(w, http.StatusBadRequest, `{"error":"text is required"}`)
		return
	}

	var user User
	if err := gw.db.First(&user, "user_id = ?", userID).Error; err != nil {
		writePlain(w, http.StatusUnauthorized, `{"error":"user not found"}`)
		return
	}

	resp, err := gw.cli.Conversation.SendMessage(gw.outgoingCtx(r.Context()),
		&conversationv1.SendMessageRequest{
			ConversationId: conversationID,
			Text:           body.Text,
			UserId:         userID,
			ChatConfig:     buildModelConfig(user.LLMProvider, user.ChatModel, true),
			TitleConfig:    buildModelConfig(user.LLMProvider, user.TitleModel, false),
		})
	if err != nil {
		writeErr(w, err)
		return
	}

	writeJSON(w, http.StatusOK, MessageFromProto(resp.GetMessage()))
}

// buildModelConfig turns a user's per-user provider + model name into the
// ModelConfig the LLM gateway understands. Provider defaults to ollama when
// the stored value is empty (e.g. freshly migrated rows).
func buildModelConfig(provider, model string, thinking bool) *llmv1.ModelConfig {
	if provider == "" {
		provider = "ollama"
	}
	cfg := &llmv1.ModelConfig{
		Name:        model,
		Temperature: 0.8,
		MaxTokens:   400,
		Thinking:    thinking,
		Options: map[string]string{
			"provider":       provider,
			"temperature":    "0.7",
			"num_ctx":        "1024",
			"num_predict":    "25",
			"top_p":          "0.9",
			"repeat_penalty": "1.1",
			"num_thread":     "8",
		},
	}
	if !thinking {
		cfg.Temperature = 0.6
		cfg.MaxTokens = 10
		cfg.Options["temperature"] = "0.7"
		cfg.Options["num_predict"] = "5"
		cfg.Options["repeat_penalty"] = "2.1"
	}
	return cfg
}

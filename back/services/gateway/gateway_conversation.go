package main

import (
	"net/http"
	"time"

	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"
)

// createConversationResponse and conversationResponse keep the JSON keys the
// frontend consumes (selectors read ConversationID/Title/Titel).
type createConversationResponse struct {
	ConversationID string     `json:"conversationId"`
	CreatedAt      *time.Time `json:"createdAt"`
	UserID         string     `json:"userId"`
	AssistantID    string     `json:"assistantId"`
	Title          string     `json:"title"`
}

type conversationResponse struct {
	ConversationID string     `json:"conversationId"`
	CreatedAt      *time.Time `json:"createdAt"`
	AssistantID    string     `json:"assistantId"`
	Title          string     `json:"title"`
}

// handleCreateConversation forwards POST /api/v1/conversations to
// ConversationService.
func (gw *Gateway) handleCreateConversation(w http.ResponseWriter, r *http.Request) {
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	var body struct {
		AssistantID *string `json:"assistantId"`
	}
	if err := decodeJSON(r, &body); err != nil {
		writePlain(w, http.StatusBadRequest, `{"error":"bad request body"}`)
		return
	}

	assistantID := ""
	if body.AssistantID != nil {
		assistantID = *body.AssistantID
	}

	resp, err := gw.cli.Conversation.CreateConversation(gw.outgoingCtx(r.Context()),
		&conversationv1.CreateConversationRequest{
			AssistantId: assistantID,
			UserId:      userID,
		})
	if err != nil {
		writeErr(w, err)
		return
	}

	writeJSON(w, http.StatusOK, createConversationResponse{
		ConversationID: resp.GetConversationId().GetValue(),
		CreatedAt:      timestampToTime(resp.GetCreatedAt()),
		UserID:         userID,
		AssistantID:    resp.GetAssistantId(),
		Title:          resp.GetTitle(),
	})
}

// handleListConversations forwards GET /api/v1/conversations to
// ConversationService.
func (gw *Gateway) handleListConversations(w http.ResponseWriter, r *http.Request) {
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	resp, err := gw.cli.Conversation.ListConversations(gw.outgoingCtx(r.Context()),
		&conversationv1.ListConversationsRequest{UserId: userID})
	if err != nil {
		writeErr(w, err)
		return
	}

	conversations := make([]conversationResponse, 0, len(resp.GetConversations()))
	for _, c := range resp.GetConversations() {
		conversations = append(conversations, conversationResponse{
			ConversationID: c.GetConversationId().GetValue(),
			CreatedAt:      timestampToTime(c.GetCreatedAt()),
			AssistantID:    c.GetAssistantId(),
			Title:          c.GetTitle(),
		})
	}

	writeJSON(w, http.StatusOK, map[string]any{"conversations": conversations})
}

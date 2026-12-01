// Package db owns the Postgres + Mongo persistence for the conversation domain.
package db

import (
	"context"
	"database/sql"
	"errors"

	"github.com/google/uuid"
	shareddb "github.com/mohammedaouamri5/aurora-shared/db"
)

// ErrNotFound is returned by the stores when a row/document does not exist.
var ErrNotFound = errors.New("not found")

// Store is the Postgres conversations surface used by the service. It is an
// interface so tests can substitute an in-memory fake.
type Store interface {
	CreateConversation(ctx context.Context, userID, assistantID uuid.UUID, title string) (shareddb.Conversation, error)
	GetConversation(ctx context.Context, conversationID uuid.UUID) (shareddb.Conversation, error)
	ListConversations(ctx context.Context, userID uuid.UUID) ([]shareddb.Conversation, error)
	UpdateConversationTitle(ctx context.Context, conversationID uuid.UUID, title string) (shareddb.Conversation, error)
	ConversationExists(ctx context.Context, conversationID uuid.UUID) (bool, error)
	AssistantExists(ctx context.Context, assistantID uuid.UUID) (bool, error)
}

// Pg implements Store against the sqlc Queries generated from the shared
// schema.
type Pg struct {
	q *shareddb.Queries
}

// NewPg builds a Postgres store on the given *sql.DB.
func NewPg(sqlDB *sql.DB) *Pg {
	return &Pg{q: shareddb.New(sqlDB)}
}

func (p *Pg) CreateConversation(ctx context.Context, userID, assistantID uuid.UUID, title string) (shareddb.Conversation, error) {
	return p.q.CreateConversation(ctx, shareddb.CreateConversationParams{
		UserID:      userID,
		AssistantID: assistantID,
		Title:       title,
	})
}

func (p *Pg) GetConversation(ctx context.Context, conversationID uuid.UUID) (shareddb.Conversation, error) {
	conv, err := p.q.GetConversationByID(ctx, conversationID)
	if err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			return shareddb.Conversation{}, ErrNotFound
		}
		return shareddb.Conversation{}, err
	}
	return conv, nil
}

func (p *Pg) ListConversations(ctx context.Context, userID uuid.UUID) ([]shareddb.Conversation, error) {
	return p.q.ListConversationsByUser(ctx, userID)
}

func (p *Pg) UpdateConversationTitle(ctx context.Context, conversationID uuid.UUID, title string) (shareddb.Conversation, error) {
	return p.q.UpdateConversationTitle(ctx, shareddb.UpdateConversationTitleParams{
		ConversationID: conversationID,
		Title:          title,
	})
}

func (p *Pg) ConversationExists(ctx context.Context, conversationID uuid.UUID) (bool, error) {
	_, err := p.q.GetConversationByID(ctx, conversationID)
	if err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			return false, nil
		}
		return false, err
	}
	return true, nil
}

func (p *Pg) AssistantExists(ctx context.Context, assistantID uuid.UUID) (bool, error) {
	_, err := p.q.GetAssistantByID(ctx, assistantID)
	if err != nil {
		if errors.Is(err, sql.ErrNoRows) {
			return false, nil
		}
		return false, err
	}
	return true, nil
}

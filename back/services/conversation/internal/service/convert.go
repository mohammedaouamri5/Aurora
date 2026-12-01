package service

import (
	"github.com/google/uuid"
	shareddb "github.com/mohammedaouamri5/aurora-shared/db"
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"

	"github.com/mohammedaouamri5/aurora-conversation/internal/db"
)

func toProtoMessages(msgs []db.Message) []*commonv1.Message {
	out := make([]*commonv1.Message, len(msgs))
	for i, m := range msgs {
		out[i] = toProtoMessage(m)
	}
	return out
}

func toProtoMessage(m db.Message) *commonv1.Message {
	p := &commonv1.Message{
		Role:      m.Role,
		Content:   m.Content,
		AudioPath: m.AudioPath,
		Thinking:  m.Thinking,
	}
	if m.CreatedAt != nil {
		p.CreatedAt = &commonv1.Timestamp{
			Seconds: m.CreatedAt.Unix(),
			Nanos:   int32(m.CreatedAt.Nanosecond()),
		}
	}
	return p
}

func toSummary(c shareddb.Conversation) *conversationv1.ConversationSummary {
	return &conversationv1.ConversationSummary{
		ConversationId: &commonv1.UUID{Value: c.ConversationID.String()},
		CreatedAt: &commonv1.Timestamp{
			Seconds: c.CreatedAt.Unix(),
			Nanos:   int32(c.CreatedAt.Nanosecond()),
		},
		AssistantId: c.AssistantID.String(),
		Title:       c.Title,
	}
}

func toCreateResponse(c shareddb.Conversation) *conversationv1.CreateConversationResponse {
	return &conversationv1.CreateConversationResponse{
		ConversationId: &commonv1.UUID{Value: c.ConversationID.String()},
		CreatedAt: &commonv1.Timestamp{
			Seconds: c.CreatedAt.Unix(),
			Nanos:   int32(c.CreatedAt.Nanosecond()),
		},
		AssistantId: c.AssistantID.String(),
		Title:       c.Title,
	}
}

func parseUUID(s string) (uuid.UUID, error) {
	return uuid.Parse(s)
}

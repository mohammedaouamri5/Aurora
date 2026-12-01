package main

import (
	"encoding/base64"
	"time"

	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
)

// Message mirrors the JSON shape of the old models.Message so the frontend
// contract is preserved now that messages come back over gRPC.
type Message struct {
	CreatedAt *time.Time `json:"createdAt"`
	Role      string     `json:"role"`
	Content   string     `json:"content"`
	AudioPath string     `json:"audioPath"`
	Thinking  string     `json:"thinking,omitempty"`
	Images    []string   `json:"images,omitempty"`
	ToolCalls []ToolCall `json:"tool_calls,omitempty"`
	ToolName  string     `json:"tool_name,omitempty"`
}

type ToolCall struct {
	Name      string `json:"name"`
	Arguments string `json:"arguments"`
}

type MessageStream struct {
	ConversationID string  `json:"conversationId"`
	Message        Message `json:"message"`
}

type TitleStream struct {
	ConversationID string `json:"conversationId"`
	Title          string `json:"title"`
}

// MessageFromProto converts a gRPC message into the gateway's JSON Message.
func MessageFromProto(m *commonv1.Message) Message {
	if m == nil {
		return Message{}
	}
	out := Message{
		Role:      m.GetRole(),
		Content:   m.GetContent(),
		AudioPath: m.GetAudioPath(),
		Thinking:  m.GetThinking(),
		ToolName:  m.GetToolName(),
	}
	if ts := m.GetCreatedAt(); ts != nil {
		t := time.Unix(ts.GetSeconds(), int64(ts.GetNanos()))
		out.CreatedAt = &t
	}
	for _, img := range m.GetImages() {
		out.Images = append(out.Images, base64.StdEncoding.EncodeToString(img))
	}
	for _, tc := range m.GetToolCalls() {
		out.ToolCalls = append(out.ToolCalls, ToolCall{Name: tc.GetName(), Arguments: tc.GetArguments()})
	}
	return out
}

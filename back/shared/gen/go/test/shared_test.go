package sharedtest

import (
	"encoding/json"
	"testing"

	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"
	"google.golang.org/protobuf/proto"
)

func TestMessageRoundTrip(t *testing.T) {
	m := &commonv1.Message{
		CreatedAt: &commonv1.Timestamp{Seconds: 123, Nanos: 456},
		Role:      "user",
		Content:   "hello",
		AudioPath: "/tmp/audio.wav",
		Thinking:  "hmm",
		ToolName:  "search",
	}

	data, err := proto.Marshal(m)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}

	m2 := &commonv1.Message{}
	if err := proto.Unmarshal(data, m2); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}

	if m2.Role != "user" || m2.Content != "hello" || m2.AudioPath != "/tmp/audio.wav" || m2.Thinking != "hmm" {
		t.Fatalf("round-trip mismatch: %+v", m2)
	}
	if m2.CreatedAt.Seconds != 123 || m2.CreatedAt.Nanos != 456 {
		t.Fatalf("timestamp mismatch: %+v", m2.CreatedAt)
	}
}

func TestWaveRoundTrip(t *testing.T) {
	w := &commonv1.Wave{
		AudioInput:      "a",
		TextInput:       "t",
		AudioOutput:     "o",
		TextOutput:      "o2",
		PhoniticsOutput: "p",
	}

	data, err := proto.Marshal(w)
	if err != nil {
		t.Fatalf("marshal: %v", err)
	}

	w2 := &commonv1.Wave{}
	if err := proto.Unmarshal(data, w2); err != nil {
		t.Fatalf("unmarshal: %v", err)
	}

	if w2.AudioInput != "a" || w2.PhoniticsOutput != "p" {
		t.Fatalf("round-trip mismatch: %+v", w2)
	}
}

func TestServiceProtos(t *testing.T) {
	req := &conversationv1.CreateConversationRequest{AssistantId: "18d1b57a-d4cd-4d50-879d-b9a3a6754bdc"}
	js, err := json.Marshal(req)
	if err != nil {
		t.Fatalf("json marshal: %v", err)
	}
	if len(js) == 0 {
		t.Fatal("empty json")
	}
	if req.AssistantId != "18d1b57a-d4cd-4d50-879d-b9a3a6754bdc" {
		t.Fatalf("request mismatch: %+v", req)
	}
}
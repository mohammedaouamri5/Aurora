package main

import (
	"google.golang.org/grpc"
	"google.golang.org/grpc/credentials/insecure"

	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"
	filev1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/file/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	memoryv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/memory/v1"
	sttv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/stt/v1"
	ttsv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/tts/v1"
)

// Clients is the gateway's downstream pool: a gRPC client per microservice.
type Clients struct {
	Conversation conversationv1.ConversationServiceClient
	LLM          llmv1.LLMServiceClient
	STT          sttv1.STTServiceClient
	TTS          ttsv1.TTSServiceClient
	File         filev1.FileServiceClient
	Memory       memoryv1.MemoryServiceClient
}

func newClients(cfg Config) (*Clients, error) {
	opts := []grpc.DialOption{
		grpc.WithTransportCredentials(insecure.NewCredentials()),
		grpc.WithDefaultCallOptions(grpc.MaxCallRecvMsgSize(512 << 20)),
	}
	cc, err := grpc.NewClient(cfg.ConversationGRPCAddr, opts...)
	if err != nil {
		return nil, err
	}
	lc, err := grpc.NewClient(cfg.LLMGRPCAddr, opts...)
	if err != nil {
		return nil, err
	}
	sc, err := grpc.NewClient(cfg.STTGRPCAddr, opts...)
	if err != nil {
		return nil, err
	}
	tc, err := grpc.NewClient(cfg.TTSGRPCAddr, opts...)
	if err != nil {
		return nil, err
	}
	fc, err := grpc.NewClient(cfg.FileGRPCAddr, opts...)
	if err != nil {
		return nil, err
	}
	mc, err := grpc.NewClient(cfg.MemoryGRPCAddr, opts...)
	if err != nil {
		return nil, err
	}
	return &Clients{
		Conversation: conversationv1.NewConversationServiceClient(cc),
		LLM:          llmv1.NewLLMServiceClient(lc),
		STT:          sttv1.NewSTTServiceClient(sc),
		TTS:          ttsv1.NewTTSServiceClient(tc),
		File:         filev1.NewFileServiceClient(fc),
		Memory:       memoryv1.NewMemoryServiceClient(mc),
	}, nil
}

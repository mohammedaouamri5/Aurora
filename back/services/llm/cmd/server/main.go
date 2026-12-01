package main

import (
	"context"
	"log"
	"net"
	"os"
	"os/signal"
	"syscall"
	"time"

	"github.com/mohammedaouamri5/aurora-llm/internal/llm"
	"github.com/mohammedaouamri5/aurora-llm/internal/model"
	"github.com/mohammedaouamri5/aurora-llm/internal/server"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/health"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"
	"google.golang.org/grpc/reflection"
)

func main() {
	port := os.Getenv("LLM_PORT")
	if port == "" {
		port = "50053"
	}

	ollamaAdapter, err := llm.NewOllama()
	if err != nil {
		log.Fatalf("failed to init ollama client: %v", err)
	}
	// A single generation can be slow: loading a large model off disk plus
	// inference on a CPU-only box comfortably exceeds a minute. Overridable
	// for callers that need a tighter bound.
	if raw := os.Getenv("LLM_REQUEST_TIMEOUT"); raw != "" {
		d, err := time.ParseDuration(raw)
		if err != nil || d < 0 {
			log.Fatalf("invalid LLM_REQUEST_TIMEOUT %q: %v", raw, err)
		}
		ollamaAdapter.SetTimeout(d)
		log.Printf("llm request timeout: %s", d)
	}

	studioAdapter := llm.NewStudio(os.Getenv("LMSTUDIO_URL"))
	if m := os.Getenv("EMBED_MODEL"); m != "" {
		model.DefaultEmbed.Name = m
	}

	lis, err := net.Listen("tcp", ":"+port)
	if err != nil {
		log.Fatalf("failed to listen on :%s: %v", port, err)
	}

	gs := grpc.NewServer()
	llmv1.RegisterLLMServiceServer(gs, server.NewService(ollamaAdapter, studioAdapter))

	healthSrv := health.NewServer()
	healthSrv.SetServingStatus("aurora.llm.v1.LLMService", healthpb.HealthCheckResponse_SERVING)
	healthpb.RegisterHealthServer(gs, healthSrv)
	reflection.Register(gs)

	go func() {
		if err := gs.Serve(lis); err != nil {
			log.Fatalf("grpc server exited: %v", err)
		}
	}()
	log.Printf("aurora-llm gRPC listening on :%s", port)

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	<-ctx.Done()
	log.Print("shutting down")
	gs.GracefulStop()
}

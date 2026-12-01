package main

import (
	"context"
	"database/sql"
	"fmt"
	"log"
	"net"
	"os"
	"os/signal"
	"syscall"
	"time"

	_ "github.com/lib/pq"
	"github.com/mohammedaouamri5/aurora-conversation/internal/db"
	"github.com/mohammedaouamri5/aurora-conversation/internal/llmclient"
	"github.com/mohammedaouamri5/aurora-conversation/internal/ragclient"
	"github.com/mohammedaouamri5/aurora-conversation/internal/service"
	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"
	"go.mongodb.org/mongo-driver/mongo"
	"go.mongodb.org/mongo-driver/mongo/options"
	"google.golang.org/grpc"
	"google.golang.org/grpc/health"
	healthpb "google.golang.org/grpc/health/grpc_health_v1"
	"google.golang.org/grpc/reflection"
)

func getenv(key, fallback string) string {
	if v := os.Getenv(key); v != "" {
		return v
	}
	return fallback
}

// connectMongo dials and pings mongo, retrying every second until timeout.
// The dial+ping context is bounded per attempt so a refused connection returns
// fast instead of eating the whole budget on the first try.
func connectMongo(uri string, timeout time.Duration) (*mongo.Client, error) {
	deadline := time.Now().Add(timeout)
	var lastErr error
	for attempt := 1; ; attempt++ {
		ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
		client, err := mongo.Connect(ctx, options.Client().ApplyURI(uri))
		if err == nil {
			err = client.Ping(ctx, nil)
		}
		cancel()
		if err == nil {
			return client, nil
		}
		lastErr = err
		if client != nil {
			_ = client.Disconnect(context.Background())
		}
		if time.Now().After(deadline) {
			return nil, fmt.Errorf("mongo unreachable after %s: %w", timeout, lastErr)
		}
		log.Printf("mongo not ready (attempt %d): %v; retrying in 1s", attempt, lastErr)
		time.Sleep(time.Second)
	}
}

func main() {
	port := getenv("CONVERSATION_PORT", "50052")
	databaseURL := getenv("DATABASE_URL", "postgres://postgres:password1234@localhost:6500/Aurora?sslmode=disable")
	mongoURI := getenv("MONGO_URI", "mongodb://localhost:27017")
	llmAddr := getenv("LLM_ADDR", "localhost:50053")
	memoryAddr := getenv("MEMORY_ADDR", "localhost:50057")
	fileAddr := getenv("FILE_ADDR", "localhost:50056")

	if m := os.Getenv("CHAT_MODEL"); m != "" {
		service.MainChatter.Name = m
	}
	if t := os.Getenv("CHAT_THINKING"); t == "false" {
		service.MainChatter.Thinking = false
	}
	if m := os.Getenv("TITLE_MODEL"); m != "" {
		service.TitelGenerator.Name = m
	}

	sqlDB, err := sql.Open("postgres", databaseURL)
	if err != nil {
		log.Fatalf("failed to open postgres: %v", err)
	}
	if err := sqlDB.Ping(); err != nil {
		log.Fatalf("failed to ping postgres: %v", err)
	}

	// Mongo may still be booting when `make dev-up` brings the whole stack up
	// at once, so retry for a bounded window instead of crashing on the first
	// refused connection. A genuinely absent Mongo still fails, just ~30s later.
	mongoClient, err := connectMongo(mongoURI, 30*time.Second)
	if err != nil {
		log.Fatalf("failed to connect to mongo: %v", err)
	}

	llmClient, err := llmclient.New(llmAddr)
	if err != nil {
		log.Fatalf("failed to dial LLM service: %v", err)
	}
	defer llmClient.Close()

	ragClient, err := ragclient.New(memoryAddr, fileAddr)
	if err != nil {
		log.Fatalf("failed to dial memory/file services: %v", err)
	}
	defer ragClient.Close()

	lis, err := net.Listen("tcp", ":"+port)
	if err != nil {
		log.Fatalf("failed to listen on :%s: %v", port, err)
	}

	gs := grpc.NewServer(
		grpc.MaxRecvMsgSize(512<<20),
		grpc.MaxSendMsgSize(512<<20),
	)
	conversationv1.RegisterConversationServiceServer(gs, service.NewService(
		db.NewPg(sqlDB),
		db.NewMongo(mongoClient.Database("Aurora")),
		llmClient,
		ragClient,
		ragClient,
	))

	healthSrv := health.NewServer()
	healthSrv.SetServingStatus("aurora.conversation.v1.ConversationService", healthpb.HealthCheckResponse_SERVING)
	healthpb.RegisterHealthServer(gs, healthSrv)
	reflection.Register(gs)

	go func() {
		if err := gs.Serve(lis); err != nil {
			log.Fatalf("grpc server exited: %v", err)
		}
	}()
	log.Printf("aurora-conversation gRPC listening on :%s", port)

	ctx, stop := signal.NotifyContext(context.Background(), syscall.SIGINT, syscall.SIGTERM)
	defer stop()
	<-ctx.Done()
	log.Print("shutting down")
	gs.GracefulStop()
}

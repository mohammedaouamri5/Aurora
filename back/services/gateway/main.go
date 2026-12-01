// Package main is the Aurora API gateway: a thin HTTP layer that terminates
// TLS, auth, WebSockets and user management locally, then forwards every
// domain request to its gRPC microservice (conversation, file, llm, stt, tts,
// memory). It mirrors the structure of a conventional gateway service
// (c.f. sontral-server's loadbalancer).
package main

import (
	"log"
	"net/http"
	"os"
	"os/signal"
	"sync"
	"syscall"

	"github.com/go-chi/chi/v5"
	"github.com/go-chi/chi/v5/middleware"
	"github.com/joho/godotenv"
	"github.com/minio/minio-go/v7"
	"gorm.io/gorm"
)

type Gateway struct {
	cfg Config
	db  *gorm.DB
	cli *Clients
	hub *Hub

	s3Once    sync.Once
	s3        *minio.Client
	s3InitErr error
}

func main() {
	_ = godotenv.Load()
	_ = godotenv.Load("app.env")

	cfg := loadConfig()

	db, err := connectDB(cfg)
	if err != nil {
		log.Fatalf("connect db: %v", err)
	}
	cli, err := newClients(cfg)
	if err != nil {
		log.Fatalf("grpc clients: %v", err)
	}

	gw := &Gateway{cfg: cfg, db: db, cli: cli, hub: NewHub()}

	r := chi.NewRouter()
	r.Use(middleware.RealIP)
	r.Use(middleware.Logger)
	r.Use(middleware.Recoverer)
	// Long-running routes opt out via a streaming context; everything else
	// keeps the 30s budget. A local model can easily take longer than that to
	// load and answer, so the LLM routes would otherwise be cut off.
	r.Use(gw.requestTimeout)
	r.Use(gw.cors)

	gw.routes(r)

	go gw.watchConversations()

	srv := &http.Server{
		Addr:    ":" + cfg.HTTPPort,
		Handler: r,
	}

	go func() {
		log.Printf("gateway HTTPS listening on :%s", cfg.HTTPPort)
		if err := srv.ListenAndServeTLS(cfg.TLSCert, cfg.TLSKey); err != nil && err != http.ErrServerClosed {
			log.Fatalf("https serve: %v", err)
		}
	}()

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, syscall.SIGINT, syscall.SIGTERM)
	<-stop
}

// routes registers every gateway endpoint on r.
//
// It is a method on Gateway rather than inline in main so the route table can be
// built against a throwaway Gateway in tests: routing mistakes (a trailing
// slash silently 404ing the path a client already calls) are otherwise only
// visible by booting the whole service.
func (gw *Gateway) routes(r chi.Router) {
	r.Get("/health", gw.handleHealth)
	r.Get("/ping", gw.handlePing)

	r.Post("/api/auth/register", gw.handleRegister)
	r.Post("/api/auth/login", gw.handleLogin)
	r.Post("/api/auth/RegisterLogin", gw.handleRegisterLogin)
	r.Post("/api/auth/refresh", gw.handleRefresh)

	r.Group(func(r chi.Router) {
		r.Use(gw.authMiddleware)

		r.Get("/api/auth/me", gw.handleMe)
		r.Patch("/api/auth/me", gw.handleUpdateMe)
		r.Post("/api/auth/logout", gw.handleLogout)

		// ---- users (admin/dev helper) ----
		r.Get("/api/v1/users", gw.handleListUsers)

		// ---- llm gateway (chat, streaming, vision, reasoning) ----
		r.Get("/api/v1/llm/models", gw.handleListModels)
		r.Post("/api/v1/llm/chat", gw.handleLLMChat)
		r.Post("/api/v1/llm/stream", gw.handleLLMStream)
		r.Get("/api/v1/llm/model", gw.handleLLMShowModel)
		r.Post("/api/v1/llm/unload", gw.handleLLMUnload)

		// ---- conversations gateway ----
		r.Route("/api/v1/conversations", func(r chi.Router) {
			r.Post("/", gw.handleCreateConversation)
			r.Get("/", gw.handleListConversations)
			r.Get("/{id}/messages", gw.handleGetMessages)
			r.Post("/{id}/messages", gw.handleSendMessage)
		})

		// ---- files (RAG) gateway ----
		r.Route("/api/v1/files", func(r chi.Router) {
			r.Post("/upload", gw.handleUploadFile)
			r.Get("/", gw.handleListFiles)
		})

		// ---- agent (skills + workflows + streaming) gateway ----
		//
		// Aurora runs locally: the agent service and the skill executors it
		// registers are all on this machine or this network, so the full registry
		// surface is proxied like any other endpoint. Note the ordering -- chi
		// prefers a static segment over a parameter, so "reindex" is a distinct
		// route from "{id}".
		r.Route("/api/v1/agent/skills", func(r chi.Router) {
			r.Get("/", gw.handleAgentSkills)
			r.Post("/", gw.handleRegisterSkill)
			r.Post("/reindex", gw.handleReindexSkills)
			// "index" before "{id}": chi prefers the static segment, but only
			// because it is registered first. Reversed, browsing would dispatch
			// to the detail handler with id "index".
			r.Get("/index", gw.handleBrowseSkillIndex)
			r.Get("/{id}", gw.handleAgentSkillDetail)
			r.Delete("/{id}", gw.handleDeprecateSkill)
		})
		r.Route("/api/v1/agent/workflows", func(r chi.Router) {
			r.Post("/", gw.handleCreateWorkflow)
			r.Get("/", gw.handleListWorkflows)
			r.Get("/{id}/turns", gw.handleWorkflowTurns)
			// The trace: what a run did, step by step. The result lookup is nested
			// under it because a result is only readable through the workflow that
			// produced it -- the agent service checks the trace before reading the
			// store, so the boundary is the workflow, not the result id.
			r.Get("/{id}/trace", gw.handleWorkflowTrace)
			r.Get("/{id}/results/{resultId}", gw.handleWorkflowResult)
			r.Delete("/{id}", gw.handleWorkflowDelete)
		})
		r.Post("/api/v1/agent/stream", gw.handleAgentStream)
		r.Post("/api/v1/agent/invoke", gw.handleAgentInvoke)
		r.Get("/api/v1/agent/models", gw.handleAgentModels)

		// ---- voice (STT/TTS) gateway ----
		r.Post("/api/v1/stt/transcribe", gw.handleSTTTranscribe)
		r.Route("/api/v1/tts", func(r chi.Router) {
			r.Post("/synthesize", gw.handleTTSSynthesize)
			r.Post("/stream", gw.handleTTSStream)
			r.Get("/voices", gw.handleTTSVoices)
			r.Post("/voices", gw.handleTTSAddVoice)
			r.Get("/audio/*", gw.handleTTSAudio)
		})

		// ---- realtime gateway ----
		r.Get("/ws", gw.handleWS)
	})
}

func (gw *Gateway) handleHealth(w http.ResponseWriter, r *http.Request) {
	writePlain(w, http.StatusOK, `{"status":"ok"}`)
}

func (gw *Gateway) handlePing(w http.ResponseWriter, r *http.Request) {
	writePlain(w, http.StatusOK, `{"status":"ok"}`)
}

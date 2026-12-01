// Package service implements aurora.conversation.v1.ConversationService.
package service

import (
	"context"
	"errors"
	"log/slog"
	"strings"
	"sync"
	"time"

	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"
	filev1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/file/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	memoryv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/memory/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/metadata"
	"google.golang.org/grpc/status"

	"github.com/mohammedaouamri5/aurora-conversation/internal/db"
)

// LLM is the model backend used by the reply + title flows. It is satisfied
// by llmclient.Client; tests substitute a stub.
type LLM interface {
	Chat(ctx context.Context, messages []*commonv1.Message, cfg *llmv1.ModelConfig) (content, thinking string, err error)
	GenerateTitle(ctx context.Context, messages []*commonv1.Message, cfg *llmv1.ModelConfig) (title string, err error)
}

// Memory is the long-term memory gateway used by the context builder and the
// extraction trigger. Satisfied by ragclient.Client; tests substitute a stub.
type Memory interface {
	Search(ctx context.Context, req *memoryv1.SearchRequest) (*memoryv1.SearchResponse, error)
	Extract(ctx context.Context, req *memoryv1.ExtractRequest) (*memoryv1.ExtractResponse, error)
}

// Files is the document retrieval gateway used by the context builder.
type Files interface {
	Retrieve(ctx context.Context, req *filev1.RetrieveRequest) (*filev1.RetrieveResponse, error)
}

// Context limits for concurrent memory + file retrieval (goal §19).
const (
	memoryContextLimit = 5
	fileContextLimit   = 5
)

// Timeouts bound the async work so a stuck downstream call can never leak
// goroutines or silently hold a reply forever.
const (
	chatReplyTimeout     = 120 * time.Second
	titleTimeout         = 30 * time.Second
	extractTimeout       = 30 * time.Second
	retrievalTimeout     = 10 * time.Second
	requestIDMetadataKey = "x-request-id"
)

// ctxKey is a private context key namespace for the service.
type ctxKey int

const (
	ctxKeyRequestID ctxKey = iota
)

// requestID reads the trace id injected by the gateway (x-request-id
// metadata) so async goroutines can log it too.
func requestID(ctx context.Context) string {
	if rid, ok := ctx.Value(ctxKeyRequestID).(string); ok {
		return rid
	}
	if md, ok := metadata.FromIncomingContext(ctx); ok {
		if v := md.Get(requestIDMetadataKey); len(v) > 0 {
			return v[0]
		}
	}
	return ""
}

// requestIDCtx returns a fresh background context that carries the request id
// from an incoming RPC, decoupled from the RPC's own deadline so async reply
// work is not cancelled when the client disconnects.
func requestIDCtx(ctx context.Context) context.Context {
	if rid := requestID(ctx); rid != "" {
		return context.WithValue(context.Background(), ctxKeyRequestID, rid)
	}
	return context.Background()
}

// cache is the service-local CurrentChats sync.Map replacement.
type cache struct {
	mu sync.RWMutex
	m  map[string][]db.Message
}

func newCache() *cache {
	return &cache{m: make(map[string][]db.Message)}
}

func (c *cache) Load(id string) ([]db.Message, bool) {
	c.mu.RLock()
	defer c.mu.RUnlock()
	msgs, ok := c.m[id]
	if !ok {
		return nil, false
	}
	out := make([]db.Message, len(msgs))
	copy(out, msgs)
	return out, true
}

func (c *cache) Store(id string, msgs []db.Message) {
	c.mu.Lock()
	defer c.mu.Unlock()
	out := make([]db.Message, len(msgs))
	copy(out, msgs)
	c.m[id] = out
}

// Service implements the conversation gRPC surface.
type Service struct {
	conversationv1.UnimplementedConversationServiceServer
	store    db.Store
	messages db.Messages
	llm      LLM
	memory   Memory
	files    Files
	hub      *Hub
	cache    *cache
	log      *slog.Logger

	ownersMu sync.RWMutex
	owners   map[string]string
}

// NewService wires the stores + gateways into the handler.
func NewService(store db.Store, messages db.Messages, llm LLM, memory Memory, files Files) *Service {
	return &Service{
		store:    store,
		messages: messages,
		llm:      llm,
		memory:   memory,
		files:    files,
		hub:      newHub(),
		cache:    newCache(),
		owners:   make(map[string]string),
		log:      slog.Default(),
	}
}

// CreateConversation ports API/Conversation.go NewChat: default/validate the
// assistant, insert the row, seed the [system] message in Mongo + cache.
func (s *Service) CreateConversation(ctx context.Context, req *conversationv1.CreateConversationRequest) (*conversationv1.CreateConversationResponse, error) {
	assistantIDStr := req.GetAssistantId()
	if assistantIDStr == "" {
		assistantIDStr = DefaultAssistantID
	}
	assistantID, err := parseUUID(assistantIDStr)
	if err != nil {
		return nil, status.Errorf(codes.InvalidArgument, "'%s' is invalid", assistantIDStr)
	}
	exists, err := s.store.AssistantExists(ctx, assistantID)
	if err != nil {
		return nil, status.Errorf(codes.Internal, "assistant check failed: %v", err)
	}
	if !exists {
		return nil, status.Errorf(codes.NotFound, "'%s' does not exist in 'assistant'", assistantIDStr)
	}

	userID, err := parseUUID(req.GetUserId())
	if err != nil {
		return nil, status.Errorf(codes.InvalidArgument, "'%s' is invalid", req.GetUserId())
	}

	conv, err := s.store.CreateConversation(ctx, userID, assistantID, NewChatTitle)
	if err != nil {
		return nil, status.Errorf(codes.Internal, "failed to create conversation: %v", err)
	}

	conversationID := conv.ConversationID.String()
	initial := []db.Message{{Role: "system", Content: defaultSystemPrompt}}
	if err := s.messages.Create(ctx, conversationID, initial); err != nil {
		return nil, status.Errorf(codes.Internal, "failed to seed conversation messages: %v", err)
	}
	s.cache.Store(conversationID, initial)
	s.rememberOwner(conversationID, userID.String())

	return toCreateResponse(conv), nil
}

// ListConversations ports API/Conversation.go SELECTALLConversation.
func (s *Service) ListConversations(ctx context.Context, req *conversationv1.ListConversationsRequest) (*conversationv1.ListConversationsResponse, error) {
	userID, err := parseUUID(req.GetUserId())
	if err != nil {
		return nil, status.Errorf(codes.InvalidArgument, "'%s' is invalid", req.GetUserId())
	}
	convs, err := s.store.ListConversations(ctx, userID)
	if err != nil {
		return nil, status.Errorf(codes.Internal, "failed to list conversations: %v", err)
	}
	resp := &conversationv1.ListConversationsResponse{Conversations: make([]*conversationv1.ConversationSummary, 0, len(convs))}
	for _, c := range convs {
		resp.Conversations = append(resp.Conversations, toSummary(c))
	}
	return resp, nil
}

// GetMessages ports API/Messages.go GetMessage + LoadChatFromMongo, caching
// the loaded list.
func (s *Service) GetMessages(ctx context.Context, req *conversationv1.GetMessagesRequest) (*conversationv1.GetMessagesResponse, error) {
	conversationID := req.GetConversationId()
	if err := s.authorizeConversation(ctx, conversationID, req.GetUserId()); err != nil {
		return nil, err
	}

	msgs, err := s.messages.Load(ctx, conversationID)
	if err != nil {
		if errors.Is(err, db.ErrNotFound) {
			return nil, status.Errorf(codes.NotFound, "no messages for conversation %s", conversationID)
		}
		return nil, status.Errorf(codes.Internal, "failed to load messages: %v", err)
	}
	s.cache.Store(conversationID, msgs)
	return &conversationv1.GetMessagesResponse{Messages: toProtoMessages(msgs)}, nil
}

// SendMessage ports API/Messages.go SendTextMessage: store the user message,
// trigger the async reply generation, and hand the created message back.
func (s *Service) SendMessage(ctx context.Context, req *conversationv1.SendMessageRequest) (*conversationv1.SendMessageResponse, error) {
	conversationID := req.GetConversationId()
	userID := req.GetUserId()
	if err := s.authorizeConversation(ctx, conversationID, userID); err != nil {
		return nil, err
	}
	if strings.TrimSpace(req.GetText()) == "" {
		return nil, status.Error(codes.InvalidArgument, "text is required")
	}

	now := time.Now()
	seed := requestIDCtx(ctx)
	message := db.Message{CreatedAt: &now, Role: "user", Content: req.GetText(), AudioPath: ""}
	go s.pushLogged(seed, conversationID, message)

	msgs, ok := s.cache.Load(conversationID)
	if !ok {
		loaded, err := s.messages.Load(ctx, conversationID)
		if err != nil {
			return nil, status.Errorf(codes.Internal, "failed to load messages: %v", err)
		}
		msgs = loaded
		s.cache.Store(conversationID, msgs)
	}
	msgs = append(msgs, message)
	s.cache.Store(conversationID, msgs)

	go func() {
		s.messages.Push(ctx, conversationID, message)
		s.log.Info("pushed message to mongo", "conversation_id", conversationID, "request_id", requestID(ctx))
	}()
	go s.extractMemories(conversationID, userID, message.Content, seed)
	go s.reply(conversationID, userID, msgs, seed, req.GetChatConfig(), req.GetTitleConfig())

	return &conversationv1.SendMessageResponse{Message: toProtoMessage(message)}, nil
}

// Watch streams the same events constant.Broadcast pushed to /ws/messages
// and /ws/titles, so the gateway (Phase 7) can re-publish over sockets.
//
// A non-empty user_id without a conversation_id subscribes to that user's
// events only; an empty user_id keeps the legacy internal firehose.
func (s *Service) Watch(req *conversationv1.WatchRequest, stream grpc.ServerStreamingServer[conversationv1.WatchResponse]) error {
	conversationID := req.GetConversationId()
	userID := req.GetUserId()
	var (
		ch    chan *conversationv1.WatchResponse
		unsub func()
	)
	if conversationID == "" {
		if userID == "" {
			// Empty id + empty user = internal firehose of every conversation.
			ch, unsub = s.hub.SubscribeAll()
		} else {
			if _, err := parseUUID(userID); err != nil {
				return status.Errorf(codes.InvalidArgument, "'%s' is invalid", userID)
			}
			ch, unsub = s.hub.SubscribeUser(userID)
		}
	} else {
		if userID == "" {
			if err := s.checkConversation(stream.Context(), conversationID); err != nil {
				return err
			}
		} else if err := s.authorizeConversation(stream.Context(), conversationID, userID); err != nil {
			return err
		}
		ch, unsub = s.hub.Subscribe(conversationID)
	}
	defer unsub()
	for {
		select {
		case <-stream.Context().Done():
			return stream.Context().Err()
		case event := <-ch:
			if err := stream.Send(event); err != nil {
				return err
			}
		}
	}
}

// reply ports logic/conversations.go TextResponce. It first builds the
// retrieval-augmented context from the Memory + File services (goal §17/§19),
// then asks the LLM gateway for the answer. It runs under the request-id ctx
// from the triggering SendMessage, with a bounded deadline of its own. The
// chat/title model configs come from the user's per-user settings (set by the
// gateway); nil falls back to the service defaults.
func (s *Service) reply(conversationID, userID string, msgs []db.Message, seed context.Context, chatCfg, titleCfg *llmv1.ModelConfig) {
	ctx, cancel := context.WithTimeout(seed, chatReplyTimeout)
	defer cancel()
	chatMessages := s.withContext(ctx, userID, conversationID, msgs)
	content, thinking, err := s.llm.Chat(ctx, chatMessages, cfgOr(chatCfg, MainChatter))
	if err != nil {
		s.log.Error("LLM reply failed", "conversation_id", conversationID, "error", err, "request_id", requestID(ctx))
		return
	}
	now := time.Now()
	assistant := db.Message{CreatedAt: &now, Role: "assistant", Content: content, Thinking: thinking}
	s.publishMessage(conversationID, assistant)
	msgs = append(msgs, assistant)
	s.cache.Store(conversationID, msgs)
	go  s.makeTitle(conversationID, msgs, ctx, cfgOr(titleCfg, TitelGenerator))
	go s.pushLogged(seed, conversationID, assistant)
}

// cfgOr returns override when provided, otherwise the service default.
func cfgOr(override, fallback *llmv1.ModelConfig) *llmv1.ModelConfig {
	if override != nil {
		return override
	}
	return fallback
}

// withContext returns the message list sent to the LLM with any retrieved
// memory/document context inserted immediately before the latest user turn.
func (s *Service) withContext(ctx context.Context, userID, conversationID string, msgs []db.Message) []*commonv1.Message {
	proto := toProtoMessages(msgs)
	contextMessages := s.buildContext(ctx, userID, conversationID, latestUserContent(msgs))
	if len(contextMessages) == 0 {
		return proto
	}
	insertAt := len(proto)
	for i := len(proto) - 1; i >= 0; i-- {
		if proto[i].GetRole() == "user" {
			insertAt = i
			break
		}
	}
	out := make([]*commonv1.Message, 0, len(proto)+len(contextMessages))
	out = append(out, proto[:insertAt]...)
	out = append(out, contextMessages...)
	out = append(out, proto[insertAt:]...)
	return out
}

// buildContext queries Memory and File concurrently (they are independent,
// goal §19) and renders their hits into one transient system message. Each
// retrieval is bounded by retrievalTimeout so a slow store can never stall the
// reply.
func (s *Service) buildContext(ctx context.Context, userID, conversationID, query string) []*commonv1.Message {
	if userID == "" || strings.TrimSpace(query) == "" || (s.memory == nil && s.files == nil) {
		return nil
	}

	var (
		wg       sync.WaitGroup
		memories *memoryv1.SearchResponse
		chunks   *filev1.RetrieveResponse
	)
	if s.memory != nil {
		wg.Add(1)
		go func() {
			defer wg.Done()
			mctx, cancel := context.WithTimeout(ctx, retrievalTimeout)
			defer cancel()
			resp, err := s.memory.Search(mctx, &memoryv1.SearchRequest{
				UserId: userID,
				Query:  query,
				Limit:  memoryContextLimit,
			})
			if err != nil {
				s.log.Warn("memory retrieval failed", "conversation_id", conversationID, "error", err, "request_id", requestID(ctx))
				return
			}
			memories = resp
		}()
	}
	if s.files != nil {
		wg.Add(1)
		go func() {
			defer wg.Done()
			fctx, cancel := context.WithTimeout(ctx, retrievalTimeout)
			defer cancel()
			resp, err := s.files.Retrieve(fctx, &filev1.RetrieveRequest{
				UserId:         userID,
				ConversationId: conversationID,
				Query:          query,
				Limit:          fileContextLimit,
			})
			if err != nil {
				s.log.Warn("file retrieval failed", "conversation_id", conversationID, "error", err, "request_id", requestID(ctx))
				return
			}
			chunks = resp
		}()
	}
	wg.Wait()

	var sections []string
	if memories != nil && len(memories.GetResults()) > 0 {
		var b strings.Builder
		b.WriteString("Long-term memory about the user (may be outdated; the user's latest message wins):\n")
		for _, m := range memories.GetResults() {
			if c := strings.TrimSpace(m.GetContent()); c != "" {
				b.WriteString("- " + c + "\n")
			}
		}
		sections = append(sections, strings.TrimRight(b.String(), "\n"))
	}
	if chunks != nil && len(chunks.GetChunks()) > 0 {
		var b strings.Builder
		b.WriteString("Relevant excerpts from the user's documents:\n")
		for _, c := range chunks.GetChunks() {
			if t := strings.TrimSpace(c.GetText()); t != "" {
				b.WriteString("- " + t + "\n")
			}
		}
		sections = append(sections, strings.TrimRight(b.String(), "\n"))
	}
	if len(sections) == 0 {
		return nil
	}
	return []*commonv1.Message{{Role: "system", Content: strings.Join(sections, "\n\n")}}
}

// extractMemories fires the memory service's extraction pipeline for the
// user-authored message (assistant output is never treated as a fact).
func (s *Service) extractMemories(conversationID, userID, text string, seed context.Context) {
	if s.memory == nil || userID == "" || strings.TrimSpace(text) == "" {
		return
	}
	ctx, cancel := context.WithTimeout(seed, extractTimeout)
	defer cancel()
	if _, err := s.memory.Extract(ctx, &memoryv1.ExtractRequest{
		UserId:         userID,
		ConversationId: conversationID,
		Messages:       []*commonv1.Message{{Role: "user", Content: text}},
	}); err != nil {
		s.log.Warn("memory extraction failed", "conversation_id", conversationID, "error", err, "request_id", requestID(ctx))
	}
}

func latestUserContent(msgs []db.Message) string {
	for i := len(msgs) - 1; i >= 0; i-- {
		if msgs[i].Role == "user" {
			return msgs[i].Content
		}
	}
	return ""
}

// makeTitle ports logic/conversations.go MakeTitle minus the socket + DB
// ownership of Phase 7/8: LLM-generated titles go through the LLM service.
func (s *Service) makeTitle(conversationID string, msgs []db.Message, seed context.Context, titleCfg *llmv1.ModelConfig) {
	var userMsgs []db.Message
	for _, m := range msgs {
		if m.Role == "user" {
			userMsgs = append(userMsgs, m)
		}
	}
	if len(userMsgs) < 5 {
		return
	}

	ctx, cancel := context.WithTimeout(seed, titleTimeout)
	defer cancel()
	convUUID, err := parseUUID(conversationID)
	if err != nil {
		return
	}
	conv, err := s.store.GetConversation(ctx, convUUID)
	if err != nil {
		s.log.Error("failed to load current title", "conversation_id", conversationID, "error", err, "request_id", requestID(ctx))
		return
	}
	if conv.Title != "" && conv.Title != NewChatTitle {
		return
	}

	title, err := s.llm.GenerateTitle(ctx, toProtoMessages(msgs), titleCfg)
	if err != nil {
		s.log.Error("failed to generate title", "conversation_id", conversationID, "error", err, "request_id", requestID(ctx))
		return
	}
	if title == "" {
		return
	}

	if _, err := s.store.UpdateConversationTitle(ctx, convUUID, title); err != nil {
		s.log.Error("failed to update title", "conversation_id", conversationID, "error", err, "request_id", requestID(ctx))
		return
	}
	s.publishTitle(conversationID, title)
}

func (s *Service) publishMessage(conversationID string, m db.Message) {
	owner := s.ownerOf(context.Background(), conversationID)
	s.hub.Publish(conversationID, owner, &conversationv1.WatchResponse{
		UserId: owner,
		Event: &conversationv1.WatchResponse_MessageEvent{
			MessageEvent: &commonv1.MessageStreamEvent{ConversationId: conversationID, Message: toProtoMessage(m)},
		},
	})
}

func (s *Service) publishTitle(conversationID, title string) {
	owner := s.ownerOf(context.Background(), conversationID)
	s.hub.Publish(conversationID, owner, &conversationv1.WatchResponse{
		UserId: owner,
		Event: &conversationv1.WatchResponse_TitleEvent{
			TitleEvent: &commonv1.TitleStreamEvent{ConversationId: conversationID, Title: title},
		},
	})
}

func (s *Service) pushLogged(ctx context.Context, conversationID string, m db.Message) {
	if err := s.messages.Push(ctx, conversationID, m); err != nil {
		if ctx.Err() != nil {
			return
		}
		s.log.Warn("failed to push message to mongo", "conversation_id", conversationID, "error", err, "request_id", requestID(ctx))
	}
}

func (s *Service) checkConversation(ctx context.Context, id string) error {
	u, err := parseUUID(id)
	if err != nil {
		return status.Errorf(codes.InvalidArgument, "'%s' is invalid", id)
	}
	exists, err := s.store.ConversationExists(ctx, u)
	if err != nil {
		return status.Errorf(codes.Internal, "conversation check failed: %v", err)
	}
	if !exists {
		return status.Errorf(codes.NotFound, "'%s' does not exist", id)
	}
	return nil
}

// authorizeConversation resolves the conversation owner and rejects access
// by anyone else (goal §7/§24). Domain authorization lives in the owning
// service; the gateway only forwards the authenticated user_id.
func (s *Service) authorizeConversation(ctx context.Context, conversationID, userID string) error {
	id, err := parseUUID(conversationID)
	if err != nil {
		return status.Errorf(codes.InvalidArgument, "'%s' is invalid", conversationID)
	}
	uid, err := parseUUID(userID)
	if err != nil {
		return status.Error(codes.Unauthenticated, "user identity is required")
	}
	conv, err := s.store.GetConversation(ctx, id)
	if err != nil {
		if errors.Is(err, db.ErrNotFound) {
			return status.Errorf(codes.NotFound, "'%s' does not exist", conversationID)
		}
		return status.Errorf(codes.Internal, "conversation check failed: %v", err)
	}
	if conv.UserID != uid {
		return status.Error(codes.PermissionDenied, "conversation does not belong to user")
	}
	s.rememberOwner(conversationID, uid.String())
	return nil
}

func (s *Service) rememberOwner(conversationID, userID string) {
	if conversationID == "" || userID == "" {
		return
	}
	s.ownersMu.Lock()
	s.owners[conversationID] = userID
	s.ownersMu.Unlock()
}

// ownerOf resolves (and caches) the conversation owner for event routing.
func (s *Service) ownerOf(ctx context.Context, conversationID string) string {
	s.ownersMu.RLock()
	owner, ok := s.owners[conversationID]
	s.ownersMu.RUnlock()
	if ok {
		return owner
	}
	id, err := parseUUID(conversationID)
	if err != nil {
		return ""
	}
	conv, err := s.store.GetConversation(ctx, id)
	if err != nil {
		return ""
	}
	owner = conv.UserID.String()
	s.rememberOwner(conversationID, owner)
	return owner
}

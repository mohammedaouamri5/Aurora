package service

import (
	"context"
	"fmt"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/google/uuid"
	shareddb "github.com/mohammedaouamri5/aurora-shared/db"
	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"
	filev1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/file/v1"
	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
	memoryv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/memory/v1"
	"google.golang.org/grpc"
	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	"github.com/mohammedaouamri5/aurora-conversation/internal/db"
)

func eventually(t *testing.T, cond func() bool, timeout ...time.Duration) {
	t.Helper()
	deadline := time.Now().Add(5 * time.Second)
	if len(timeout) > 0 {
		deadline = time.Now().Add(timeout[0])
	}
	for time.Now().Before(deadline) {
		if cond() {
			return
		}
		time.Sleep(5 * time.Millisecond)
	}
	t.Fatal("condition not met within deadline")
}

type fakeStore struct {
	mu         sync.Mutex
	convs      map[uuid.UUID]*shareddb.Conversation
	assistants map[uuid.UUID]bool
	titleCalls int
}

func newFakeStore() *fakeStore {
	return &fakeStore{convs: map[uuid.UUID]*shareddb.Conversation{}, assistants: map[uuid.UUID]bool{}}
}

func (f *fakeStore) CreateConversation(_ context.Context, userID, assistantID uuid.UUID, title string) (shareddb.Conversation, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	now := time.Now()
	c := shareddb.Conversation{ConversationID: uuid.New(), CreatedAt: now, UserID: userID, AssistantID: assistantID, Title: title, UpdatedAt: now}
	f.convs[c.ConversationID] = &c
	return c, nil
}

func (f *fakeStore) GetConversation(_ context.Context, id uuid.UUID) (shareddb.Conversation, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	c, ok := f.convs[id]
	if !ok {
		return shareddb.Conversation{}, db.ErrNotFound
	}
	return *c, nil
}

func (f *fakeStore) ListConversations(_ context.Context, userID uuid.UUID) ([]shareddb.Conversation, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	var out []shareddb.Conversation
	for _, c := range f.convs {
		if c.UserID == userID {
			out = append(out, *c)
		}
	}
	return out, nil
}

func (f *fakeStore) UpdateConversationTitle(_ context.Context, id uuid.UUID, title string) (shareddb.Conversation, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	c, ok := f.convs[id]
	if !ok {
		return shareddb.Conversation{}, db.ErrNotFound
	}
	c.Title = title
	f.titleCalls++
	return *c, nil
}

func (f *fakeStore) ConversationExists(_ context.Context, id uuid.UUID) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	_, ok := f.convs[id]
	return ok, nil
}

func (f *fakeStore) AssistantExists(_ context.Context, id uuid.UUID) (bool, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.assistants[id], nil
}

type fakeMessages struct {
	mu    sync.Mutex
	convs map[string][]db.Message
}

func newFakeMessages() *fakeMessages {
	return &fakeMessages{convs: map[string][]db.Message{}}
}

func (f *fakeMessages) Push(_ context.Context, cid string, msg db.Message) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.convs[cid] = append(f.convs[cid], msg)
	return nil
}

func (f *fakeMessages) Load(_ context.Context, cid string) ([]db.Message, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	msgs, ok := f.convs[cid]
	if !ok {
		return nil, db.ErrNotFound
	}
	out := make([]db.Message, len(msgs))
	copy(out, msgs)
	return out, nil
}

func (f *fakeMessages) Create(_ context.Context, cid string, msgs []db.Message) error {
	f.mu.Lock()
	defer f.mu.Unlock()
	if _, ok := f.convs[cid]; ok {
		return nil
	}
	f.convs[cid] = append([]db.Message{}, msgs...)
	return nil
}

func (f *fakeMessages) hasRole(cid, role, content string) bool {
	f.mu.Lock()
	defer f.mu.Unlock()
	for _, m := range f.convs[cid] {
		if m.Role == role && (content == "" || m.Content == content) {
			return true
		}
	}
	return false
}

type fakeLLM struct {
	mu           sync.Mutex
	chatContent  string
	title        string
	titleErr     error
	chatCalls    int
	lastMessages []*commonv1.Message
}

func newFakeLLM() *fakeLLM {
	return &fakeLLM{chatContent: "fake assistant reply", title: "Fake Title"}
}

func (f *fakeLLM) Chat(_ context.Context, msgs []*commonv1.Message, _ *llmv1.ModelConfig) (string, string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.chatCalls++
	f.lastMessages = append([]*commonv1.Message{}, msgs...)
	return f.chatContent, "", nil
}

func (f *fakeLLM) GenerateTitle(_ context.Context, _ []*commonv1.Message, _ *llmv1.ModelConfig) (string, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	return f.title, f.titleErr
}

func (f *fakeLLM) messages() []*commonv1.Message {
	f.mu.Lock()
	defer f.mu.Unlock()
	return append([]*commonv1.Message{}, f.lastMessages...)
}

type fakeMemory struct {
	mu         sync.Mutex
	searchResp *memoryv1.SearchResponse
	searchReq  *memoryv1.SearchRequest
	extracts   []*memoryv1.ExtractRequest
}

func (f *fakeMemory) Search(_ context.Context, req *memoryv1.SearchRequest) (*memoryv1.SearchResponse, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.searchReq = req
	if f.searchResp == nil {
		return &memoryv1.SearchResponse{}, nil
	}
	return f.searchResp, nil
}

func (f *fakeMemory) Extract(_ context.Context, req *memoryv1.ExtractRequest) (*memoryv1.ExtractResponse, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.extracts = append(f.extracts, req)
	return &memoryv1.ExtractResponse{}, nil
}

func (f *fakeMemory) extractCount() int {
	f.mu.Lock()
	defer f.mu.Unlock()
	return len(f.extracts)
}

type fakeFiles struct {
	mu      sync.Mutex
	resp    *filev1.RetrieveResponse
	lastReq *filev1.RetrieveRequest
}

func (f *fakeFiles) Retrieve(_ context.Context, req *filev1.RetrieveRequest) (*filev1.RetrieveResponse, error) {
	f.mu.Lock()
	defer f.mu.Unlock()
	f.lastReq = req
	if f.resp == nil {
		return &filev1.RetrieveResponse{}, nil
	}
	return f.resp, nil
}

type fakeWatchServer struct {
	grpc.ServerStreamingServer[conversationv1.WatchResponse]
	ctx  context.Context
	send func(*conversationv1.WatchResponse) error
}

func (f *fakeWatchServer) Context() context.Context { return f.ctx }
func (f *fakeWatchServer) Send(m *conversationv1.WatchResponse) error {
	return f.send(m)
}

type testRig struct {
	svc      *Service
	store    *fakeStore
	messages *fakeMessages
	llm      *fakeLLM
	memory   *fakeMemory
	files    *fakeFiles
	userID   string
}

func newTestRig() *testRig {
	s := newFakeStore()
	m := newFakeMessages()
	l := newFakeLLM()
	return &testRig{svc: NewService(s, m, l, nil, nil), store: s, messages: m, llm: l}
}

func newTestRigWithRAG(mem *fakeMemory, files *fakeFiles) *testRig {
	s := newFakeStore()
	m := newFakeMessages()
	l := newFakeLLM()
	return &testRig{svc: NewService(s, m, l, mem, files), store: s, messages: m, llm: l, memory: mem, files: files}
}

func (r *testRig) createConv(t *testing.T, userID string) string {
	t.Helper()
	r.store.mu.Lock()
	r.store.assistants[uuid.MustParse(DefaultAssistantID)] = true
	r.store.mu.Unlock()
	resp, err := r.svc.CreateConversation(context.Background(), &conversationv1.CreateConversationRequest{UserId: userID})
	if err != nil {
		t.Fatalf("CreateConversation: %v", err)
	}
	r.userID = userID
	return resp.GetConversationId().GetValue()
}

func (r *testRig) waitCache(t *testing.T, cid string, want int) {
	t.Helper()
	eventually(t, func() bool {
		r.svc.cache.mu.RLock()
		defer r.svc.cache.mu.RUnlock()
		return len(r.svc.cache.m[cid]) == want
	})
}

func TestCreateConversationDefaultsAssistant(t *testing.T) {
	r := newTestRig()
	uid := uuid.NewString()
	convID := r.createConv(t, uid)
	if !r.messages.hasRole(convID, "system", defaultSystemPrompt) {
		t.Fatal("seeded system message missing after Create")
	}
	r.store.mu.Lock()
	defer r.store.mu.Unlock()
	c := r.store.convs[uuid.MustParse(convID)]
	if c.Title != NewChatTitle {
		t.Fatalf("expected title %q, got %q", NewChatTitle, c.Title)
	}
}

func TestCreateConversationUnknownAssistant(t *testing.T) {
	r := newTestRig()
	_, err := r.svc.CreateConversation(context.Background(), &conversationv1.CreateConversationRequest{UserId: uuid.NewString()})
	if status.Code(err) != codes.NotFound {
		t.Fatalf("expected NotFound, got %v", err)
	}
}

func TestCreateConversationInvalidIDs(t *testing.T) {
	r := newTestRig()
	r.store.mu.Lock()
	r.store.assistants[uuid.MustParse(DefaultAssistantID)] = true
	r.store.mu.Unlock()

	_, err := r.svc.CreateConversation(context.Background(), &conversationv1.CreateConversationRequest{UserId: "bad"})
	if status.Code(err) != codes.InvalidArgument {
		t.Fatalf("expected InvalidArgument for user, got %v", err)
	}
	_, err = r.svc.CreateConversation(context.Background(), &conversationv1.CreateConversationRequest{UserId: uuid.NewString(), AssistantId: "bad"})
	if status.Code(err) != codes.InvalidArgument {
		t.Fatalf("expected InvalidArgument for assistant, got %v", err)
	}
}

func TestListConversations(t *testing.T) {
	r := newTestRig()
	uid := uuid.NewString()
	_ = r.createConv(t, uid)
	resp, err := r.svc.ListConversations(context.Background(), &conversationv1.ListConversationsRequest{UserId: uid})
	if err != nil {
		t.Fatalf("ListConversations: %v", err)
	}
	if len(resp.GetConversations()) != 1 {
		t.Fatalf("expected 1, got %d", len(resp.GetConversations()))
	}
}

func TestGetMessages(t *testing.T) {
	r := newTestRig()
	convID := r.createConv(t, uuid.NewString())
	resp, err := r.svc.GetMessages(context.Background(), &conversationv1.GetMessagesRequest{ConversationId: convID, UserId: r.userID})
	if err != nil {
		t.Fatalf("GetMessages: %v", err)
	}
	if len(resp.GetMessages()) != 1 || resp.GetMessages()[0].GetRole() != "system" {
		t.Fatalf("expected seeded system message, got %+v", resp.GetMessages())
	}
}

func TestGetMessagesErrors(t *testing.T) {
	r := newTestRig()
	_, err := r.svc.GetMessages(context.Background(), &conversationv1.GetMessagesRequest{ConversationId: uuid.NewString(), UserId: uuid.NewString()})
	if status.Code(err) != codes.NotFound {
		t.Fatalf("expected NotFound, got %v", err)
	}
	_, err = r.svc.GetMessages(context.Background(), &conversationv1.GetMessagesRequest{ConversationId: "bad", UserId: uuid.NewString()})
	if status.Code(err) != codes.InvalidArgument {
		t.Fatalf("expected InvalidArgument, got %v", err)
	}
	_, err = r.svc.GetMessages(context.Background(), &conversationv1.GetMessagesRequest{ConversationId: uuid.NewString()})
	if status.Code(err) != codes.Unauthenticated {
		t.Fatalf("expected Unauthenticated for missing identity, got %v", err)
	}
}

func TestPermissionDeniedForForeignConversation(t *testing.T) {
	r := newTestRig()
	owner := uuid.NewString()
	convID := r.createConv(t, owner)
	intruder := uuid.NewString()

	_, err := r.svc.GetMessages(context.Background(), &conversationv1.GetMessagesRequest{ConversationId: convID, UserId: intruder})
	if status.Code(err) != codes.PermissionDenied {
		t.Fatalf("GetMessages: expected PermissionDenied, got %v", err)
	}
	_, err = r.svc.SendMessage(context.Background(), &conversationv1.SendMessageRequest{ConversationId: convID, UserId: intruder, Text: "hi"})
	if status.Code(err) != codes.PermissionDenied {
		t.Fatalf("SendMessage: expected PermissionDenied, got %v", err)
	}
}

func TestSendMessageStoresUserAndReplies(t *testing.T) {
	r := newTestRig()
	convID := r.createConv(t, uuid.NewString())
	r.waitCache(t, convID, 1)

	resp, err := r.svc.SendMessage(context.Background(), &conversationv1.SendMessageRequest{ConversationId: convID, UserId: r.userID, Text: "hello"})
	if err != nil {
		t.Fatalf("SendMessage: %v", err)
	}
	if resp.GetMessage().GetRole() != "user" || resp.GetMessage().GetContent() != "hello" {
		t.Fatalf("unexpected echo: %+v", resp.GetMessage())
	}
	r.waitCache(t, convID, 3)
	eventually(t, func() bool { return r.messages.hasRole(convID, "user", "hello") })
	eventually(t, func() bool { return r.messages.hasRole(convID, "assistant", "fake assistant reply") })
}

func TestSendMessageValidation(t *testing.T) {
	r := newTestRig()
	convID := r.createConv(t, uuid.NewString())
	r.waitCache(t, convID, 1)

	_, err := r.svc.SendMessage(context.Background(), &conversationv1.SendMessageRequest{ConversationId: convID, UserId: r.userID, Text: "   "})
	if status.Code(err) != codes.InvalidArgument {
		t.Fatalf("expected InvalidArgument for blank, got %v", err)
	}
	_, err = r.svc.SendMessage(context.Background(), &conversationv1.SendMessageRequest{ConversationId: uuid.NewString(), UserId: r.userID, Text: "hey"})
	if status.Code(err) != codes.NotFound {
		t.Fatalf("expected NotFound, got %v", err)
	}
}

func TestMakeTitleOnce(t *testing.T) {
	r := newTestRig()
	convID := r.createConv(t, uuid.NewString())
	r.waitCache(t, convID, 1)

	for i := 0; i < 5; i++ {
		_, err := r.svc.SendMessage(context.Background(), &conversationv1.SendMessageRequest{ConversationId: convID, UserId: r.userID, Text: fmt.Sprintf("q%d", i)})
		if err != nil {
			t.Fatalf("SendMessage %d: %v", i, err)
		}
		r.waitCache(t, convID, 1+2*(i+1))
	}
	eventually(t, func() bool {
		r.store.mu.Lock()
		defer r.store.mu.Unlock()
		return r.store.titleCalls == 1 && r.store.convs[uuid.MustParse(convID)].Title == "Fake Title"
	})

	if _, err := r.svc.SendMessage(context.Background(), &conversationv1.SendMessageRequest{ConversationId: convID, UserId: r.userID, Text: "q5"}); err != nil {
		t.Fatalf("6th send: %v", err)
	}
	time.Sleep(100 * time.Millisecond)
	r.store.mu.Lock()
	n := r.store.titleCalls
	r.store.mu.Unlock()
	if n != 1 {
		t.Fatalf("title regenerated: %d calls", n)
	}
}

func TestMakeTitleSkippedBeforeFive(t *testing.T) {
	r := newTestRig()
	convID := r.createConv(t, uuid.NewString())
	r.waitCache(t, convID, 1)

	for i := 0; i < 4; i++ {
		_, _ = r.svc.SendMessage(context.Background(), &conversationv1.SendMessageRequest{ConversationId: convID, UserId: r.userID, Text: fmt.Sprintf("q%d", i)})
		r.waitCache(t, convID, 1+2*(i+1))
	}
	time.Sleep(100 * time.Millisecond)
	r.store.mu.Lock()
	n := r.store.titleCalls
	r.store.mu.Unlock()
	if n != 0 {
		t.Fatalf("title generated too early: %d calls", n)
	}
}

func TestWatchStreamsEvents(t *testing.T) {
	r := newTestRig()
	convID := r.createConv(t, uuid.NewString())
	r.waitCache(t, convID, 1)

	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	var mu sync.Mutex
	var got []*conversationv1.WatchResponse
	send := func(m *conversationv1.WatchResponse) error {
		mu.Lock()
		defer mu.Unlock()
		got = append(got, m)
		return nil
	}
	stream := &fakeWatchServer{ctx: ctx, send: send}
	done := make(chan error, 1)
	go func() {
		done <- r.svc.Watch(&conversationv1.WatchRequest{ConversationId: convID, UserId: r.userID}, stream)
	}()

	eventually(t, func() bool {
		r.svc.hub.mu.Lock()
		defer r.svc.hub.mu.Unlock()
		return len(r.svc.hub.subs[convID]) == 1
	})

	r.svc.publishMessage(convID, db.Message{Role: "assistant", Content: "hey"})
	r.svc.publishTitle(convID, "Titled")

	eventually(t, func() bool {
		mu.Lock()
		defer mu.Unlock()
		return len(got) == 2
	})

	cancel()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("Watch did not stop")
	}

	mu.Lock()
	defer mu.Unlock()
	var sawMsg, sawTitle bool
	for _, ev := range got {
		if ev.GetMessageEvent() != nil && ev.GetMessageEvent().GetMessage().GetContent() == "hey" {
			sawMsg = true
		}
		if ev.GetTitleEvent() != nil && ev.GetTitleEvent().GetTitle() == "Titled" {
			sawTitle = true
		}
	}
	if !sawMsg || !sawTitle {
		t.Fatalf("missing events: msg=%v title=%v", sawMsg, sawTitle)
	}
}

func TestHubDropWhenFull(t *testing.T) {
	h := newHub()
	ch, _ := h.Subscribe("c")
	for i := 0; i < 17; i++ {
		h.Publish("c", "", &conversationv1.WatchResponse{})
	}
	if len(ch) != 16 {
		t.Fatalf("expected 16 buffered, got %d", len(ch))
	}
}

func TestWatchFirehoseStreamsAllConversations(t *testing.T) {
	r := newTestRig()
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()

	var mu sync.Mutex
	var got []*conversationv1.WatchResponse
	send := func(m *conversationv1.WatchResponse) error {
		mu.Lock()
		defer mu.Unlock()
		got = append(got, m)
		return nil
	}
	stream := &fakeWatchServer{ctx: ctx, send: send}
	done := make(chan error, 1)
	// Empty conversation_id = gateway firehose.
	go func() { done <- r.svc.Watch(&conversationv1.WatchRequest{}, stream) }()

	eventually(t, func() bool {
		r.svc.hub.mu.Lock()
		defer r.svc.hub.mu.Unlock()
		return len(r.svc.hub.all) == 1
	})

	// Events for any conversation (no UUID validation) reach the firehose.
	r.svc.publishMessage("any-conversation", db.Message{Role: "assistant", Content: "broadcast"})
	r.svc.publishTitle("any-conversation", "Global Title")

	eventually(t, func() bool {
		mu.Lock()
		defer mu.Unlock()
		return len(got) == 2
	})

	cancel()
	select {
	case <-done:
	case <-time.After(2 * time.Second):
		t.Fatal("Watch did not stop")
	}

	mu.Lock()
	defer mu.Unlock()
	var sawMsg, sawTitle bool
	for _, ev := range got {
		if ev.GetMessageEvent().GetConversationId() == "any-conversation" {
			sawMsg = true
		}
		if ev.GetTitleEvent().GetConversationId() == "any-conversation" {
			sawTitle = true
		}
	}
	if !sawMsg || !sawTitle {
		t.Fatalf("missing global events: msg=%v title=%v", sawMsg, sawTitle)
	}
}

func TestHubSubscribeAllUnsub(t *testing.T) {
	h := newHub()
	ch, unsub := h.SubscribeAll()
	h.Publish("c", "", &conversationv1.WatchResponse{})
	if len(ch) != 1 {
		t.Fatalf("expected 1 buffered, got %d", len(ch))
	}
	unsub()
	h.Publish("c", "", &conversationv1.WatchResponse{})
	if len(ch) != 1 {
		t.Fatalf("event delivered after unsub")
	}
}

func TestHubUserScopedPublish(t *testing.T) {
	h := newHub()
	u1, unsub1 := h.SubscribeUser("u1")
	defer unsub1()
	u2, unsub2 := h.SubscribeUser("u2")
	defer unsub2()

	h.Publish("conv", "u1", &conversationv1.WatchResponse{})
	if len(u1) != 1 || len(u2) != 0 {
		t.Fatalf("expected only u1 subscribed: u1=%d u2=%d", len(u1), len(u2))
	}
	// Owner-less events never reach user subscribers.
	h.Publish("conv", "", &conversationv1.WatchResponse{})
	if len(u1) != 1 {
		t.Fatalf("owner-less event leaked to user subscriber")
	}
}

func TestBuildContextInjectsMemoryAndFiles(t *testing.T) {
	mem := &fakeMemory{searchResp: &memoryv1.SearchResponse{
		Results: []*memoryv1.SearchResult{{Id: "m1", Content: "user likes Go"}},
	}}
	files := &fakeFiles{resp: &filev1.RetrieveResponse{
		Chunks: []*filev1.Chunk{{FileId: "f1", Text: "project is Aurora"}},
	}}
	r := newTestRigWithRAG(mem, files)
	convID := r.createConv(t, uuid.NewString())
	r.waitCache(t, convID, 1)

	if _, err := r.svc.SendMessage(context.Background(), &conversationv1.SendMessageRequest{
		ConversationId: convID, UserId: r.userID, Text: "what do I like?",
	}); err != nil {
		t.Fatalf("SendMessage: %v", err)
	}

	eventually(t, func() bool {
		for _, m := range r.llm.messages() {
			if strings.Contains(m.GetContent(), "user likes Go") {
				return true
			}
		}
		return false
	})
	var contextMessage string
	for _, m := range r.llm.messages() {
		if strings.Contains(m.GetContent(), "Long-term memory") {
			contextMessage = m.GetContent()
		}
	}
	if !strings.Contains(contextMessage, "user likes Go") || !strings.Contains(contextMessage, "project is Aurora") {
		t.Fatalf("context missing retrieval hits: %q", contextMessage)
	}
	mem.mu.Lock()
	gotUser := mem.searchReq.GetUserId()
	mem.mu.Unlock()
	if gotUser != r.userID {
		t.Fatalf("memory search not owner-scoped: %q", gotUser)
	}
	files.mu.Lock()
	gotFileUser := files.lastReq.GetUserId()
	files.mu.Unlock()
	if gotFileUser != r.userID {
		t.Fatalf("file retrieve not owner-scoped: %q", gotFileUser)
	}
}

func TestExtractTriggeredByUserMessage(t *testing.T) {
	mem := &fakeMemory{}
	r := newTestRigWithRAG(mem, &fakeFiles{})
	convID := r.createConv(t, uuid.NewString())
	r.waitCache(t, convID, 1)

	if _, err := r.svc.SendMessage(context.Background(), &conversationv1.SendMessageRequest{
		ConversationId: convID, UserId: r.userID, Text: "my name is Sam",
	}); err != nil {
		t.Fatalf("SendMessage: %v", err)
	}
	eventually(t, func() bool { return mem.extractCount() == 1 })
	mem.mu.Lock()
	defer mem.mu.Unlock()
	if mem.extracts[0].GetUserId() != r.userID {
		t.Fatalf("extract user mismatch: %q", mem.extracts[0].GetUserId())
	}
	if len(mem.extracts[0].GetMessages()) != 1 || mem.extracts[0].GetMessages()[0].GetRole() != "user" {
		t.Fatalf("extract should only carry the user message: %+v", mem.extracts[0].GetMessages())
	}
}

func TestBuildContextSkipsWithoutUserOrQuery(t *testing.T) {
	r := newTestRigWithRAG(&fakeMemory{}, &fakeFiles{})
	if msgs := r.svc.buildContext(context.Background(), "", "c", "q"); msgs != nil {
		t.Fatalf("expected nil context without user, got %+v", msgs)
	}
	if msgs := r.svc.buildContext(context.Background(), uuid.NewString(), "c", "   "); msgs != nil {
		t.Fatalf("expected nil context without query, got %+v", msgs)
	}
}

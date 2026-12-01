package service

import (
	"sync"

	conversationv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/conversation/v1"
)

// Hub fans Watch events out to every subscriber of a conversation, mirroring
// constant.Broadcast: per-subscriber buffered channels with best-effort,
// non-blocking publishes so a slow reader never stalls the reply flow.
type Hub struct {
	mu    sync.Mutex
	subs  map[string]map[chan *conversationv1.WatchResponse]struct{}
	users map[string]map[chan *conversationv1.WatchResponse]struct{}
	all   map[chan *conversationv1.WatchResponse]struct{}
}

func newHub() *Hub {
	return &Hub{
		subs:  make(map[string]map[chan *conversationv1.WatchResponse]struct{}),
		users: make(map[string]map[chan *conversationv1.WatchResponse]struct{}),
		all:   make(map[chan *conversationv1.WatchResponse]struct{}),
	}
}

// Subscribe registers a channel for the conversation and returns an unsub
// func. The channel is buffered (watchBuf); events are dropped when full.
func (h *Hub) Subscribe(conversationID string) (ch chan *conversationv1.WatchResponse, unsub func()) {
	ch = make(chan *conversationv1.WatchResponse, 16)
	h.mu.Lock()
	if h.subs[conversationID] == nil {
		h.subs[conversationID] = make(map[chan *conversationv1.WatchResponse]struct{})
	}
	h.subs[conversationID][ch] = struct{}{}
	h.mu.Unlock()

	unsub = func() {
		h.mu.Lock()
		defer h.mu.Unlock()
		if m, ok := h.subs[conversationID]; ok {
			delete(m, ch)
			if len(m) == 0 {
				delete(h.subs, conversationID)
			}
		}
	}
	return ch, unsub
}

// SubscribeAll registers a firehose subscriber that receives the events of
// every conversation in one stream (used by the gateway to fan out to all
// websockets). The channel is buffered; events are dropped when full.
func (h *Hub) SubscribeAll() (ch chan *conversationv1.WatchResponse, unsub func()) {
	ch = make(chan *conversationv1.WatchResponse, 16)
	h.mu.Lock()
	h.all[ch] = struct{}{}
	h.mu.Unlock()

	unsub = func() {
		h.mu.Lock()
		defer h.mu.Unlock()
		delete(h.all, ch)
	}
	return ch, unsub
}

// SubscribeUser registers a channel for every conversation owned by userID
// (used by the authenticated gateway so one socket only sees its own events).
func (h *Hub) SubscribeUser(userID string) (ch chan *conversationv1.WatchResponse, unsub func()) {
	ch = make(chan *conversationv1.WatchResponse, 16)
	h.mu.Lock()
	if h.users[userID] == nil {
		h.users[userID] = make(map[chan *conversationv1.WatchResponse]struct{})
	}
	h.users[userID][ch] = struct{}{}
	h.mu.Unlock()

	unsub = func() {
		h.mu.Lock()
		defer h.mu.Unlock()
		if m, ok := h.users[userID]; ok {
			delete(m, ch)
			if len(m) == 0 {
				delete(h.users, userID)
			}
		}
	}
	return ch, unsub
}

// Publish sends the event to every subscriber without blocking: the
// per-conversation subscribers, the owner's user subscribers, and the
// firehose subscribers.
func (h *Hub) Publish(conversationID, ownerID string, event *conversationv1.WatchResponse) {
	h.mu.Lock()
	defer h.mu.Unlock()
	for ch := range h.subs[conversationID] {
		select {
		case ch <- event:
		default:
		}
	}
	if ownerID != "" {
		for ch := range h.users[ownerID] {
			select {
			case ch <- event:
			default:
			}
		}
	}
	for ch := range h.all {
		select {
		case ch <- event:
		default:
		}
	}
}

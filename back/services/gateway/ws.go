package main

import (
	"net/http"
	"sync"
	"time"

	"github.com/gorilla/websocket"
)

// Hub fans out upstream ConversationService events to every WebSocket client,
// scoped by (channel, user) so a user only ever receives their own events.
type Hub struct {
	mu    sync.Mutex
	conns map[string]map[*websocket.Conn]struct{}
}

func NewHub() *Hub {
	return &Hub{conns: make(map[string]map[*websocket.Conn]struct{})}
}

func (h *Hub) register(channel, userID string, c *websocket.Conn) {
	key := channel + "/" + userID
	h.mu.Lock()
	defer h.mu.Unlock()
	m := h.conns[key]
	if m == nil {
		m = make(map[*websocket.Conn]struct{})
		h.conns[key] = m
	}
	m[c] = struct{}{}
}

func (h *Hub) unregister(channel, userID string, c *websocket.Conn) {
	key := channel + "/" + userID
	h.mu.Lock()
	defer h.mu.Unlock()
	if m := h.conns[key]; m != nil {
		delete(m, c)
		if len(m) == 0 {
			delete(h.conns, key)
		}
	}
}

func (h *Hub) broadcast(channel, userID string, msg []byte) {
	key := channel + "/" + userID
	h.mu.Lock()
	defer h.mu.Unlock()
	for c := range h.conns[key] {
		if err := c.WriteMessage(websocket.TextMessage, msg); err != nil {
			_ = c.Close()
			delete(h.conns[key], c)
		}
	}
}

var wsUpgrader = websocket.Upgrader{
	ReadBufferSize:  1024,
	WriteBufferSize: 4096,
	CheckOrigin:     func(_ *http.Request) bool { return true },
}

// handleWS upgrades a socket on /ws?channel=messages|titles&token=... — the
// channel query param picks which event bus the client subscribes to.
func (gw *Gateway) handleWS(w http.ResponseWriter, r *http.Request) {
	channel := r.URL.Query().Get("channel")
	if channel == "" {
		channel = "messages"
	}
	if channel != "messages" && channel != "titles" {
		writePlain(w, http.StatusBadRequest, `{"error":"invalid channel"}`)
		return
	}
	userID := userFromCtx(r.Context())
	if userID == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}

	conn, err := wsUpgrader.Upgrade(w, r, nil)
	if err != nil {
		return
	}
	gw.hub.register(channel, userID, conn)
	defer gw.hub.unregister(channel, userID, conn)

	done := make(chan struct{})
	go func() {
		defer close(done)
		for {
			if _, _, err := conn.ReadMessage(); err != nil {
				_ = conn.Close()
				return
			}
		}
	}()

	ticker := time.NewTicker(30 * time.Second)
	defer ticker.Stop()
	for {
		select {
		case <-done:
			return
		case <-ticker.C:
			if err := conn.WriteMessage(websocket.PingMessage, nil); err != nil {
				return
			}
		}
	}
}

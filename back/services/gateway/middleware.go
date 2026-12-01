package main

import (
	"context"
	"net/http"
	"strings"
	"time"

	"github.com/google/uuid"
	"google.golang.org/grpc/metadata"
)

type ctxKey int

const (
	ctxUserID ctxKey = iota
	ctxRequestID
)

// llmTimeoutSkips are the LLM routes that must not be cut off by the
// request budget: a local model needs time to load and stream, and the
// streaming route must outlive the timeout entirely to stay open.
var llmTimeoutSkips = map[string]bool{
	"/api/v1/llm/chat":   true,
	"/api/v1/llm/stream": true,
	"/api/v1/llm/unload": true,
}

// requestTimeout applies a default budget per request, skipping the LLM
// generation routes. A deadline is attached to the request context rather
// than enforced with a separate timer, so a client disconnect cancels the
// downstream work instead of leaving it running.
func (gw *Gateway) requestTimeout(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if llmTimeoutSkips[r.URL.Path] {
			next.ServeHTTP(w, r)
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), defaultRequestTimeout)
		defer cancel()
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

// defaultRequestTimeout bounds a non-LLM request. Generation gets a much
// larger budget in the LLM service itself.
const defaultRequestTimeout = 30 * time.Second

// requestIDFromCtx returns the per-request trace id propagated downstream.
func requestIDFromCtx(ctx context.Context) string {
	rid, _ := ctx.Value(ctxRequestID).(string)
	return rid
}

// authMiddleware authenticates every protected route. The token is read from
// the Authorization header (raw, per the frontend contract, or "Bearer
// "-prefixed) and falls back to the `?token=` query param for WebSocket
// upgrades, which browsers cannot attach headers to.
func (gw *Gateway) authMiddleware(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		tokenStr := ""
		if ah := r.Header.Get("Authorization"); ah != "" {
			if strings.HasPrefix(ah, "Bearer ") {
				tokenStr = strings.TrimPrefix(ah, "Bearer ")
			} else {
				tokenStr = ah
			}
		}
		if tokenStr == "" {
			tokenStr = r.URL.Query().Get("token")
		}
		if tokenStr == "" {
			writePlain(w, http.StatusUnauthorized, `{"error":"missing token"}`)
			return
		}
		claims, err := gw.parseToken(tokenStr)
		if err != nil {
			writeErr(w, err)
			return
		}
		if claims.Type == tokenTypeRefresh {
			writePlain(w, http.StatusUnauthorized, `{"error":"refresh token cannot access protected routes"}`)
			return
		}
		ctx := context.WithValue(r.Context(), ctxUserID, claimsUserID(claims))
		ctx = context.WithValue(ctx, ctxRequestID, newRequestID(r))
		next.ServeHTTP(w, r.WithContext(ctx))
	})
}

// newRequestID returns the incoming x-request-id or mints a fresh one so every
// downstream call and log line can be correlated across services.
func newRequestID(r *http.Request) string {
	if rid := strings.TrimSpace(r.Header.Get("X-Request-Id")); rid != "" {
		return rid
	}
	return uuid.NewString()
}

func userFromCtx(ctx context.Context) string {
	uid, _ := ctx.Value(ctxUserID).(string)
	return uid
}

// outgoingCtx attaches the gateway's internal token plus the authenticated
// identity and trace id to downstream gRPC calls.
func (gw *Gateway) outgoingCtx(ctx context.Context) context.Context {
	md := metadata.Pairs(
		"authorization", "Bearer "+gw.cfg.InternalToken,
		"x-user-id", userFromCtx(ctx),
		"x-request-id", requestIDFromCtx(ctx),
	)
	return metadata.NewOutgoingContext(ctx, md)
}

package main

import (
	"bytes"
	"encoding/json"
	"io"
	"mime/multipart"
	"net/http"
	"time"

	"google.golang.org/grpc/codes"
	"google.golang.org/grpc/status"

	commonv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/common/v1"
)

// cors keeps the permissive policy the monolith shipped (the frontend calls
// the gateway from another localhost origin) and answers preflights in place.
//
// The methods list is load-bearing, not decorative: the browser rejects any
// cross-origin request whose verb is absent here before it is ever sent. The
// settings page saves the chat/title model with PATCH /api/auth/me, so dropping
// PATCH here breaks model switching with "Did not find method in CORS header".
// Keep this in sync with the verbs the frontend actually calls.
func (gw *Gateway) cors(next http.Handler) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Access-Control-Allow-Origin", "*")
		w.Header().Set("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, HEAD, OPTIONS")
		w.Header().Set("Access-Control-Allow-Headers", "Authorization, Content-Type")
		w.Header().Set("Access-Control-Expose-Headers", "*")
		if r.Method == http.MethodOptions {
			w.WriteHeader(http.StatusNoContent)
			return
		}
		next.ServeHTTP(w, r)
	})
}

func decodeJSON(r *http.Request, dst any) error {
	body, err := io.ReadAll(r.Body)
	if err != nil {
		return err
	}
	if len(bytes.TrimSpace(body)) == 0 {
		body = []byte("{}")
	}
	return json.Unmarshal(body, dst)
}

func uploadedFiles(r *http.Request) (map[string][]*multipart.FileHeader, error) {
	if err := r.ParseMultipartForm(32 << 20); err != nil {
		return nil, err
	}
	return r.MultipartForm.File, nil
}

func writeJSON(w http.ResponseWriter, code int, msg any) {
	b, err := json.Marshal(msg)
	if err != nil {
		writePlain(w, http.StatusInternalServerError, `{"error":"marshal failed"}`)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_, _ = w.Write(b)
}

func writePlain(w http.ResponseWriter, code int, body string) {
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(code)
	_, _ = w.Write([]byte(body))
}

// writeRaw writes an arbitrary response body with an explicit content type.
func writeRaw(w http.ResponseWriter, code int, contentType string, body []byte) {
	w.Header().Set("Content-Type", contentType)
	w.WriteHeader(code)
	_, _ = w.Write(body)
}

// writeErr maps a downstream gRPC error onto the HTTP status the consumers
// used to see, so the API contract is preserved.
func writeErr(w http.ResponseWriter, err error) {
	code := http.StatusInternalServerError
	if st, ok := status.FromError(err); ok {
		switch st.Code() {
		case codes.InvalidArgument, codes.FailedPrecondition:
			code = http.StatusBadRequest
		case codes.NotFound:
			code = http.StatusNotFound
		case codes.Unauthenticated:
			code = http.StatusUnauthorized
		case codes.PermissionDenied:
			code = http.StatusForbidden
		case codes.AlreadyExists:
			code = http.StatusConflict
		case codes.Unavailable, codes.DeadlineExceeded:
			code = http.StatusServiceUnavailable
		}
	}
	b, _ := json.Marshal(map[string]string{"error": err.Error()})
	writePlain(w, code, string(b))
}

// timestampToTime converts a common.Timestamp into a *time.Time (nil-safe).
func timestampToTime(ts *commonv1.Timestamp) *time.Time {
	if ts == nil {
		return nil
	}
	t := time.Unix(ts.GetSeconds(), int64(ts.GetNanos()))
	return &t
}

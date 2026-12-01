package main

import (
	"bytes"
	"context"
	"io"
	"net/http"

	"github.com/go-chi/chi/v5"
)

// agentBase returns the upstream agent service base URL.
func (gw *Gateway) agentBase() string {
	return gw.cfg.AgentHTTPAddr
}

// newAgentRequest builds an upstream request against the agent service,
// injecting the authenticated user id (the gateway owns auth; the upstream
// trusts X-Aurora-User-Id) and preserving the client's JSON body.
func (gw *Gateway) newAgentRequest(r *http.Request, method, path string, body io.Reader) (*http.Request, error) {
	req, err := http.NewRequestWithContext(r.Context(), method, gw.agentBase()+path, body)
	if err != nil {
		return nil, err
	}
	if userID := userFromCtx(r.Context()); userID != "" {
		req.Header.Set("X-Aurora-User-Id", userID)
	}
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	req.Header.Set("Accept", "application/json, text/event-stream")
	return req, nil
}

// proxyAgentJSON forwards a JSON request to the agent service and echoes the
// response verbatim (status + body), so the agent's own error contracts pass
// through untouched.
func (gw *Gateway) proxyAgentJSON(w http.ResponseWriter, r *http.Request, method, path string) {
	var body io.Reader
	if r.Body != nil && (method == http.MethodPost || method == http.MethodPatch || method == http.MethodDelete) {
		b, err := io.ReadAll(r.Body)
		if err != nil {
			writeJSON(w, http.StatusBadRequest, map[string]string{"error": "bad request body"})
			return
		}
		if len(b) > 0 {
			body = bytes.NewReader(b)
		}
	}
	req, err := gw.newAgentRequest(r, method, path, body)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": "agent service unreachable"})
		return
	}
	defer resp.Body.Close()
	bodyBytes, _ := io.ReadAll(resp.Body)
	contentType := resp.Header.Get("Content-Type")
	if contentType == "" {
		contentType = "application/json"
	}
	writeRaw(w, resp.StatusCode, contentType, bodyBytes)
}

// proxyAgentSSE forwards POST /agent/stream to the agent service and pumps its
// text/event-stream back as-is. The upstream request intentionally uses a
// background context so long runs survive the gateway's 30s timeout middleware
// (the client still controls its side of the stream).
func (gw *Gateway) proxyAgentSSE(w http.ResponseWriter, r *http.Request) {
	b, err := io.ReadAll(r.Body)
	if err != nil {
		writeJSON(w, http.StatusBadRequest, map[string]string{"error": "bad request body"})
		return
	}
	if len(b) == 0 {
		b = []byte("{}")
	}
	req, err := http.NewRequestWithContext(context.Background(), http.MethodPost,
		gw.agentBase()+"/agent/stream", bytes.NewReader(b))
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": err.Error()})
		return
	}
	req.Header.Set("Content-Type", "application/json")
	if userID := userFromCtx(r.Context()); userID != "" {
		req.Header.Set("X-Aurora-User-Id", userID)
	}

	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		writeJSON(w, http.StatusBadGateway, map[string]string{"error": "agent service unreachable"})
		return
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		bodyBytes, _ := io.ReadAll(resp.Body)
		writeplainOrJSON(w, resp.StatusCode, bodyBytes)
		return
	}

	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-cache")
	w.Header().Set("X-Accel-Buffering", "no")
	w.WriteHeader(http.StatusOK)
	flusher, ok := w.(http.Flusher)
	if !ok {
		_, _ = io.Copy(w, resp.Body)
		return
	}
	buf := make([]byte, 4096)
	for {
		n, rerr := resp.Body.Read(buf)
		if n > 0 {
			if _, werr := w.Write(buf[:n]); werr != nil {
				return
			}
			flusher.Flush()
		}
		if rerr != nil {
			return
		}
	}
}

// ---- route handlers -------------------------------------------------------

// handleAgentModels proxies GET /api/v1/agent/models -- the chat models a run may
// name, and which one it gets by default. The client renders this as the model
// picker, so a missing route here shows up as an empty picker rather than an
// error: the agent service owns the allowlist, the gateway only forwards it.
func (gw *Gateway) handleAgentModels(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyAgentJSON(w, r, http.MethodGet, "/models")
}

// handleAgentSkills proxies GET /api/v1/agent/skills.
func (gw *Gateway) handleAgentSkills(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyAgentJSON(w, r, http.MethodGet, "/skills")
}

// handleAgentSkillDetail proxies GET /api/v1/agent/skills/{id} -- one skill's
// metadata, its input/output interface and the phrasings it is retrievable by.
// handleBrowseSkillIndex proxies GET /api/v1/agent/skills/index -- what Qdrant
// actually holds, grouped by skill. Distinct from the list endpoint, which
// reads Postgres: this is the view of what retrieval can reach.
func (gw *Gateway) handleBrowseSkillIndex(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyAgentJSON(w, r, http.MethodGet, "/skills/index")
}

func (gw *Gateway) handleAgentSkillDetail(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	id := chi.URLParam(r, "id")
	gw.proxyAgentJSON(w, r, http.MethodGet, "/skills/"+id)
}

// handleRegisterSkill proxies POST /api/v1/agent/skills: create or update a
// skill in the registry of record. The agent service reindexes it on the way in,
// so a newly registered skill is discoverable as soon as this returns.
func (gw *Gateway) handleRegisterSkill(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyAgentJSON(w, r, http.MethodPost, "/skills")
}

// handleDeprecateSkill proxies DELETE /api/v1/agent/skills/{id}.
//
// Deprecation is soft: the row stays, because the registry is the record of what
// was installed. Taking a skill out of the index is not the same as forgetting
// it existed.
func (gw *Gateway) handleDeprecateSkill(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	id := chi.URLParam(r, "id")
	gw.proxyAgentJSON(w, r, http.MethodDelete, "/skills/"+id)
}

// handleReindexSkills proxies POST /api/v1/agent/skills/reindex, which
// regenerates the whole Qdrant collection from the Postgres rows. This is the
// recovery path when the index is suspected of having drifted.
func (gw *Gateway) handleReindexSkills(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyAgentJSON(w, r, http.MethodPost, "/skills/reindex")
}

// handleAgentInvoke proxies POST /api/v1/agent/invoke -- the non-streaming run,
// for scripted callers and clients that want the whole result at once rather
// than an event stream.
func (gw *Gateway) handleAgentInvoke(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyAgentJSON(w, r, http.MethodPost, "/agent/invoke")
}

// handleCreateWorkflow proxies POST /api/v1/agent/workflows.
func (gw *Gateway) handleCreateWorkflow(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyAgentJSON(w, r, http.MethodPost, "/workflows")
}

// handleListWorkflows proxies GET /api/v1/agent/workflows.
func (gw *Gateway) handleListWorkflows(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyAgentJSON(w, r, http.MethodGet, "/workflows")
}

// handleWorkflowTurns proxies GET /api/v1/agent/workflows/{id}/turns.
func (gw *Gateway) handleWorkflowTurns(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	id := chi.URLParam(r, "id")
	gw.proxyAgentJSON(w, r, http.MethodGet, "/workflows/"+id+"/turns")
}

// handleWorkflowDelete proxies DELETE /api/v1/agent/workflows/{id}.
func (gw *Gateway) handleWorkflowDelete(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	id := chi.URLParam(r, "id")
	gw.proxyAgentJSON(w, r, http.MethodDelete, "/workflows/"+id)
}

// handleWorkflowTrace proxies GET /api/v1/agent/workflows/{id}/trace -- every
// model call, tool call and stored result of a run, in order. The transcript
// says what the model answered; this is what it took to get there.
func (gw *Gateway) handleWorkflowTrace(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	id := chi.URLParam(r, "id")
	gw.proxyAgentJSON(w, r, http.MethodGet, "/workflows/"+id+"/trace")
}

// handleWorkflowResult proxies GET /api/v1/agent/workflows/{id}/results/{resultId}.
// Scoped under the workflow on purpose: the agent service only serves a result
// the workflow's own trace recorded.
func (gw *Gateway) handleWorkflowResult(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	id := chi.URLParam(r, "id")
	resultID := chi.URLParam(r, "resultId")
	gw.proxyAgentJSON(w, r, http.MethodGet, "/workflows/"+id+"/results/"+resultID)
}

// handleAgentStream proxies POST /api/v1/agent/stream (SSE).
func (gw *Gateway) handleAgentStream(w http.ResponseWriter, r *http.Request) {
	if userFromCtx(r.Context()) == "" {
		writePlain(w, http.StatusUnauthorized, `{"error":"unauthorized"}`)
		return
	}
	gw.proxyAgentSSE(w, r)
}

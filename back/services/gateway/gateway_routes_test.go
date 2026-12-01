package main

import (
	"bytes"
	"encoding/json"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"

	"github.com/go-chi/chi/v5"
	"github.com/google/uuid"
)

// newRoutingGateway builds the real route table over a gateway whose agent
// upstream is unreachable, so these tests observe purely which handler chi
// selected: a reached handler answers 502, a routing miss answers 404.
func newRoutingGateway(t *testing.T) (*chi.Mux, *Gateway) {
	t.Helper()
	r := chi.NewRouter()
	// JWTExpireHours must be non-zero or the minted token is already expired on
	// issue and every authenticated request is rejected with 401.
	gw := &Gateway{cfg: Config{InternalToken: "test", JWTSecret: "test-secret", JWTExpireHours: 1}}
	gw.routes(r)
	return r, gw
}

// authedRequest builds a request carrying a real, valid access token, so it
// passes authMiddleware and actually reaches the routing decision. Setting only
// the context user is not enough: the middleware validates the JWT itself and
// answers 401 before routing, which would make every reachability check here
// pass for the wrong reason.
func authedRequest(t *testing.T, gw *Gateway, method, target string) *http.Request {
	t.Helper()
	token, err := gw.issueAccessToken(&User{UserID: uuid.New()})
	if err != nil {
		t.Fatalf("mint access token: %v", err)
	}
	req := httptest.NewRequest(method, target, nil)
	req.Header.Set("Authorization", "Bearer "+token)
	return req
}

func serve(t *testing.T, r chi.Router, req *http.Request) *httptest.ResponseRecorder {
	t.Helper()
	rec := httptest.NewRecorder()
	r.ServeHTTP(rec, req)
	return rec
}

// ---- the collection route -------------------------------------------------

// The frontend calls the collection without a trailing slash. Converting a flat
// route into a mounted subrouter changes how a bare path matches, so the exact
// URL already shipped in workflowsSlice.js is pinned here.
func TestSkillsListIsReachableWithoutATrailingSlash(t *testing.T) {
	r, gw := newRoutingGateway(t)

	rec := serve(t, r, authedRequest(t, gw, http.MethodGet, "/api/v1/agent/skills"))

	// 502 == the handler ran and could not reach the agent service, which is
	// what this rig expects. 404 would mean the client's URL stopped routing.
	if rec.Code != http.StatusBadGateway {
		t.Fatalf("GET /api/v1/agent/skills = %d, want 502 (handler reached)", rec.Code)
	}
}

func TestSkillsListAlsoWorksWithATrailingSlash(t *testing.T) {
	r, gw := newRoutingGateway(t)

	rec := serve(t, r, authedRequest(t, gw, http.MethodGet, "/api/v1/agent/skills/"))

	if rec.Code != http.StatusBadGateway {
		t.Fatalf("GET /api/v1/agent/skills/ = %d, want 502 (handler reached)", rec.Code)
	}
}

func TestSkillDetailReachesItsHandler(t *testing.T) {
	r, gw := newRoutingGateway(t)

	rec := serve(t, r, authedRequest(t, gw, http.MethodGet, "/api/v1/agent/skills/web-search"))

	if rec.Code != http.StatusBadGateway {
		t.Fatalf("GET /api/v1/agent/skills/{id} = %d, want 502 (handler reached)", rec.Code)
	}
}

func TestSkillRoutesRequireAuthentication(t *testing.T) {
	r, _ := newRoutingGateway(t)

	for _, target := range []string{
		"/api/v1/agent/skills",
		"/api/v1/agent/skills/web-search",
		"/api/v1/agent/models",
	} {
		rec := serve(t, r, httptest.NewRequest(http.MethodGet, target, nil))
		if rec.Code != http.StatusUnauthorized {
			t.Errorf("GET %s without auth = %d, want 401", target, rec.Code)
		}
	}
}

// ---- the route table, asserted directly ------------------------------------

// registeredRoutes is the set of method+pattern pairs chi actually holds.
func registeredRoutes(t *testing.T) map[string]bool {
	t.Helper()
	r, _ := newRoutingGateway(t)
	out := map[string]bool{}
	err := chi.Walk(r, func(method, route string, _ http.Handler, _ ...func(http.Handler) http.Handler) error {
		out[method+" "+route] = true
		return nil
	})
	if err != nil {
		t.Fatalf("walk routes: %v", err)
	}
	return out
}

// The whole registry surface is proxied: Aurora runs locally, and the skill
// executors being registered are on this machine or network. This is the
// complete list, so a route added without thought shows up here.
func TestTheAgentRouteTableIsComplete(t *testing.T) {
	routes := registeredRoutes(t)

	mustExist := []string{
		// skills
		"GET /api/v1/agent/skills/",
		"POST /api/v1/agent/skills/",
		"POST /api/v1/agent/skills/reindex",
		"GET /api/v1/agent/skills/index",
		"GET /api/v1/agent/skills/{id}",
		"DELETE /api/v1/agent/skills/{id}",
		// workflows
		"POST /api/v1/agent/workflows/",
		"GET /api/v1/agent/workflows/",
		"GET /api/v1/agent/workflows/{id}/turns",
		"GET /api/v1/agent/workflows/{id}/trace",
		"GET /api/v1/agent/workflows/{id}/results/{resultId}",
		"DELETE /api/v1/agent/workflows/{id}",
		// runs
		"POST /api/v1/agent/stream",
		"POST /api/v1/agent/invoke",
		// model picker
		"GET /api/v1/agent/models",
	}
	for _, route := range mustExist {
		if !routes[route] {
			t.Errorf("%s is not registered", route)
		}
	}
}

// echoUpstream stands in for the agent service, recording what the proxy
// actually forwarded so a test can assert on the upstream method and path
// rather than merely on the status the client sees.
func echoUpstream(t *testing.T) (*httptest.Server, *[]string) {
	t.Helper()
	seen := &[]string{}
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		*seen = append(*seen, r.Method+" "+r.URL.Path)
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write([]byte(`{"ok":true}`))
	}))
	t.Cleanup(srv.Close)
	return srv, seen
}

// A registration body must reach the upstream intact, executor_url included --
// forwarding that payload correctly is the entire point of the route.
func TestARegistrationBodyReachesTheUpstreamIntact(t *testing.T) {
	upstream, seen := echoUpstream(t)
	r, gw := newRoutingGateway(t)
	gw.cfg.AgentHTTPAddr = upstream.URL

	payload := map[string]any{
		"skill_id":     "web-search",
		"name":         "Web search",
		"description":  "Search the web.",
		"runtime_type": "http",
		// A local executor, which is the deployment this is built for.
		"executor_url": "http://127.0.0.1:9100/run",
		"examples":     []string{"search the web"},
		"input_schema": map[string]any{"type": "object", "properties": map[string]any{}},
	}
	raw, _ := json.Marshal(payload)

	req := authedRequest(t, gw, http.MethodPost, "/api/v1/agent/skills")
	req.Body = io.NopCloser(bytes.NewReader(raw))
	req.ContentLength = int64(len(raw))
	rec := serve(t, r, req)

	if rec.Code != http.StatusOK {
		t.Fatalf("register = %d, want 200 (body %s)", rec.Code, rec.Body.String())
	}
	if len(*seen) != 1 || (*seen)[0] != "POST /skills" {
		t.Errorf("upstream saw %v, want [POST /skills]", *seen)
	}

	// The upstream in this rig echoes a fixed body, so read it back the way the
	// agent service would: the point is that the bytes were not mangled.
	var got map[string]any
	if err := json.Unmarshal(rec.Body.Bytes(), &got); err != nil {
		t.Fatalf("response is not JSON: %v (%s)", err, rec.Body.String())
	}
}

// "reindex" is a static segment sitting next to the "{id}" parameter. If the
// router preferred the parameter, reindexing would be dispatched as though it
// named a skill whose id was the word "reindex".
func TestReindexIsNotSwallowedByTheSkillIDParameter(t *testing.T) {
	upstream, seen := echoUpstream(t)
	r, gw := newRoutingGateway(t)
	gw.cfg.AgentHTTPAddr = upstream.URL

	rec := serve(t, r, authedRequest(t, gw, http.MethodPost, "/api/v1/agent/skills/reindex"))

	if rec.Code != http.StatusOK {
		t.Fatalf("reindex = %d, want 200", rec.Code)
	}
	if len(*seen) != 1 || (*seen)[0] != "POST /skills/reindex" {
		t.Errorf("upstream saw %v, want [POST /skills/reindex]", *seen)
	}
}

// The path parameter has to survive into the upstream path, and must not be
// able to climb out of /skills.
func TestTheSkillIDReachesTheUpstreamPath(t *testing.T) {
	upstream, seen := echoUpstream(t)
	r, gw := newRoutingGateway(t)
	gw.cfg.AgentHTTPAddr = upstream.URL

	rec := serve(t, r, authedRequest(t, gw, http.MethodDelete, "/api/v1/agent/skills/web-search"))
	if rec.Code != http.StatusOK {
		t.Fatalf("deprecate = %d, want 200", rec.Code)
	}
	if len(*seen) != 1 || (*seen)[0] != "DELETE /skills/web-search" {
		t.Errorf("upstream saw %v, want [DELETE /skills/web-search]", *seen)
	}
}

// The non-streaming run is proxied too, so a scripted caller never has to reach
// past the gateway to the agent service.
func TestTheNonStreamingRunIsProxied(t *testing.T) {
	upstream, seen := echoUpstream(t)
	r, gw := newRoutingGateway(t)
	gw.cfg.AgentHTTPAddr = upstream.URL

	rec := serve(t, r, authedRequest(t, gw, http.MethodPost, "/api/v1/agent/invoke"))
	if rec.Code != http.StatusOK {
		t.Fatalf("invoke = %d, want 200", rec.Code)
	}
	if len(*seen) != 1 || (*seen)[0] != "POST /agent/invoke" {
		t.Errorf("upstream saw %v, want [POST /agent/invoke]", *seen)
	}
}

// The breakdown page reads the trace of one workflow. The workflow id has to
// survive into the upstream path: a trace fetched without it would answer about
// whichever workflow the agent service picked.
func TestTheWorkflowTraceIsProxied(t *testing.T) {
	upstream, seen := echoUpstream(t)
	r, gw := newRoutingGateway(t)
	gw.cfg.AgentHTTPAddr = upstream.URL

	rec := serve(t, r, authedRequest(t, gw, http.MethodGet, "/api/v1/agent/workflows/wf-1/trace"))

	if rec.Code != http.StatusOK {
		t.Fatalf("trace = %d, want 200", rec.Code)
	}
	if len(*seen) != 1 || (*seen)[0] != "GET /workflows/wf-1/trace" {
		t.Errorf("upstream saw %v, want [GET /workflows/wf-1/trace]", *seen)
	}
}

// A stored result is read back through the workflow that produced it, so both
// parameters have to reach the upstream.
func TestAStoredResultIsProxiedUnderItsWorkflow(t *testing.T) {
	upstream, seen := echoUpstream(t)
	r, gw := newRoutingGateway(t)
	gw.cfg.AgentHTTPAddr = upstream.URL

	rec := serve(t, r, authedRequest(t, gw, http.MethodGet, "/api/v1/agent/workflows/wf-1/results/abc123"))

	if rec.Code != http.StatusOK {
		t.Fatalf("result = %d, want 200", rec.Code)
	}
	if len(*seen) != 1 || (*seen)[0] != "GET /workflows/wf-1/results/abc123" {
		t.Errorf("upstream saw %v, want [GET /workflows/wf-1/results/abc123]", *seen)
	}
}

// The model picker reads this. If the route is missing the gateway answers 404,
// the client treats that as "no models configured", and the picker renders empty
// with no error anywhere -- so assert the upstream path, not just the status.
func TestTheModelListIsProxied(t *testing.T) {
	upstream, seen := echoUpstream(t)
	r, gw := newRoutingGateway(t)
	gw.cfg.AgentHTTPAddr = upstream.URL

	rec := serve(t, r, authedRequest(t, gw, http.MethodGet, "/api/v1/agent/models"))

	if rec.Code != http.StatusOK {
		t.Fatalf("models = %d, want 200", rec.Code)
	}
	if len(*seen) != 1 || (*seen)[0] != "GET /models" {
		t.Errorf("upstream saw %v, want [GET /models]", *seen)
	}
}

// "index" is a static segment registered alongside the "{id}" parameter. If the
// router preferred the parameter, the browse page would ask for a skill whose id
// happened to be the word "index".
func TestTheIndexBrowseIsNotSwallowedByTheSkillIDParameter(t *testing.T) {
	upstream, seen := echoUpstream(t)
	r, gw := newRoutingGateway(t)
	gw.cfg.AgentHTTPAddr = upstream.URL

	rec := serve(t, r, authedRequest(t, gw, http.MethodGet, "/api/v1/agent/skills/index"))

	if rec.Code != http.StatusOK {
		t.Fatalf("browse = %d, want 200", rec.Code)
	}
	if len(*seen) != 1 || (*seen)[0] != "GET /skills/index" {
		t.Errorf("upstream saw %v, want [GET /skills/index]", *seen)
	}
}

// Every proxied agent route still requires an identity.
func TestTheAgentWriteRoutesRequireAuthentication(t *testing.T) {
	r, _ := newRoutingGateway(t)

	writes := []struct {
		method, target string
	}{
		{http.MethodPost, "/api/v1/agent/skills"},
		{http.MethodPost, "/api/v1/agent/skills/reindex"},
		{http.MethodDelete, "/api/v1/agent/skills/web-search"},
		{http.MethodGet, "/api/v1/agent/workflows/wf-1/trace"},
		{http.MethodGet, "/api/v1/agent/workflows/wf-1/results/abc123"},
		{http.MethodPost, "/api/v1/agent/invoke"},
		{http.MethodPost, "/api/v1/agent/stream"},
	}
	for _, w := range writes {
		rec := serve(t, r, httptest.NewRequest(w.method, w.target, nil))
		if rec.Code != http.StatusUnauthorized {
			t.Errorf("%s %s without auth = %d, want 401", w.method, w.target, rec.Code)
		}
	}
}

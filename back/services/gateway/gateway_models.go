package main

import (
	"net/http"

	llmv1 "github.com/mohammedaouamri5/aurora-shared/pb/aurora/llm/v1"
)

// handleListModels proxies the LLM service's ListModels RPC, exposing one
// flat list of every model available on the configured providers.
//
// Pass ?capabilities=1 to include per-model capability detection (vision,
// tools, thinking, context length). It costs one extra round trip per model,
// so it is opt-in and the picker can fetch it lazily.
func (gw *Gateway) handleListModels(w http.ResponseWriter, r *http.Request) {
	withCaps := r.URL.Query().Get("capabilities") == "1" ||
		r.URL.Query().Get("capabilities") == "true"

	resp, err := gw.cli.LLM.ListModels(gw.outgoingCtx(r.Context()), &llmv1.ListModelsRequest{
		IncludeCapabilities: withCaps,
	})
	if err != nil {
		writeErr(w, err)
		return
	}

	models := make([]map[string]any, 0, len(resp.GetModels()))
	for _, m := range resp.GetModels() {
		models = append(models, modelInfoToJSON(m))
	}
	writeJSON(w, http.StatusOK, map[string]any{"models": models})
}

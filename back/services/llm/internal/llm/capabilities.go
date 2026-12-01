package llm

import (
	"context"
	"strings"
	"sync"
	"time"

	ollama "github.com/ollama/ollama/api"
	"github.com/ollama/ollama/types/model"
)

// Capabilities describes what a model can do, as reported by the provider
// itself rather than inferred from its name. Callers use it to decide
// whether to offer an image attachment, a reasoning toggle or tool use.
type Capabilities struct {
	// Vision is true when the model accepts image input.
	Vision bool
	// Tools is true when the model can emit tool calls.
	Tools bool
	// Thinking is true when the model supports a reasoning stage.
	Thinking bool
	// Embedding is true when the model produces embeddings rather than text.
	Embedding bool
	// Completion is true when the model produces chat completions.
	Completion bool
	// HasProjector is true when the model ships a vision projector.
	HasProjector bool
	// ContextLength is the trained context window, 0 when unknown.
	ContextLength int
	// Raw holds the provider's capability strings verbatim.
	Raw []string
	// Known is false when the provider could not report capabilities.
	Known bool
}

// capabilityCacheTTL bounds how long a Show result is reused. Capabilities
// are a property of an installed model and change only on pull, so a long
// TTL keeps the model picker cheap.
const capabilityCacheTTL = 5 * time.Minute

// capabilitiesCaches capabilities per model name, per provider client.
type capabilityCache struct {
	mu      sync.RWMutex
	entries map[string]capabilityEntry
}

type capabilityEntry struct {
	caps  Capabilities
	cached time.Time
}

func newCapabilityCache() *capabilityCache {
	return &capabilityCache{entries: make(map[string]capabilityEntry)}
}

// get returns a cached entry if it is still fresh.
func (c *capabilityCache) get(name string) (Capabilities, bool) {
	c.mu.RLock()
	defer c.mu.RUnlock()
	e, ok := c.entries[name]
	if !ok || time.Since(e.cached) > capabilityCacheTTL {
		return Capabilities{}, false
	}
	return e.caps, true
}

// put stores an entry under name.
func (c *capabilityCache) put(name string, caps Capabilities) {
	c.mu.Lock()
	defer c.mu.Unlock()
	c.entries[name] = capabilityEntry{caps: caps, cached: time.Now()}
}

// invalidate drops a cached entry, so the next lookup re-queries the provider.
func (c *capabilityCache) invalidate(name string) {
	c.mu.Lock()
	defer c.mu.Unlock()
	delete(c.entries, name)
}

// Capabilities reports a model's capabilities, querying Ollama's Show
// endpoint and caching the result. It returns Known=false when the model is
// not installed, so callers can distinguish "no vision" from "unknown".
func (o *Ollama) Capabilities(ctx context.Context, name string) Capabilities {
	if caps, ok := o.caps.get(name); ok {
		return caps
	}

	resp, err := o.client.Show(ctx, &ollama.ShowRequest{Model: name})
	if err != nil {
		// Leave the miss uncached so a model pulled later is picked up.
		return Capabilities{}
	}

	caps := capabilitiesFromShow(resp)
	o.caps.put(name, caps)
	return caps
}

// capabilitiesFromShow translates the provider's Show response.
func capabilitiesFromShow(resp *ollama.ShowResponse) Capabilities {
	caps := Capabilities{
		HasProjector: len(resp.ProjectorInfo) > 0,
		Known:        true,
	}
	for _, c := range resp.Capabilities {
		caps.Raw = append(caps.Raw, string(c))
		switch model.Capability(c) {
		case model.CapabilityVision:
			caps.Vision = true
		case model.CapabilityTools:
			caps.Tools = true
		case model.CapabilityThinking:
			caps.Thinking = true
		case model.CapabilityEmbedding:
			caps.Embedding = true
		case model.CapabilityCompletion:
			caps.Completion = true
		}
	}
	// A projector is a reliable vision signal on servers too old to report
	// the vision capability explicitly.
	if caps.HasProjector {
		caps.Vision = true
	}
	caps.ContextLength = contextLengthFromModelInfo(resp.ModelInfo)
	return caps
}

// contextLengthFromModelInfo digs the trained context window out of the
// model_info map. Ollama keys it per tensor architecture, e.g.
// "<arch>.context_length".
func contextLengthFromModelInfo(info map[string]any) int {
	for k, v := range info {
		if !strings.HasSuffix(k, ".context_length") {
			continue
		}
		switch n := v.(type) {
		case float64:
			return int(n)
		case int:
			return n
		case int64:
			return int(n)
		}
	}
	return 0
}

// SupportsImages reports whether a model can accept image input. An unknown
// model is allowed through: refusing on missing metadata would block models
// that are perfectly capable, so the provider is left to decide.
func (c Capabilities) SupportsImages() bool {
	return !c.Known || c.Vision
}

// SupportsThinking reports whether a model honours a reasoning control. An
// unknown model is allowed through, since the provider validates it anyway.
func (c Capabilities) SupportsThinking() bool {
	return !c.Known || c.Thinking
}

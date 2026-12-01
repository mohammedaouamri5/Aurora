# Graph Report - agent  (2026-10-02)

## Corpus Check
- Corpus is ~25,590 words - fits in a single context window. You may not need a graph.

## Summary
- 852 nodes · 1707 edges · 48 communities (37 shown, 11 thin omitted)
- Extraction: 96% EXTRACTED · 4% INFERRED · 0% AMBIGUOUS · INFERRED: 67 edges (avg confidence: 0.9)
- Token cost: 0 input · 0 output

## Community Hubs (Navigation)
- Service Config, DB and API Routes
- README Architecture Overview
- Fixed Meta-Tool Surface
- Skill Discovery Index
- Composition Root and Embedding Client
- Skill Execution and Dispatch
- Live Stack Integration Tests
- HTTP API Tests
- Skill Registry of Record
- HTTP Executor and Registry Tests
- Index Unit Tests
- Streaming and Scripted Model Tests
- Live Index Tests
- Result Store Tests
- Skill Pinning and Prompt Prep
- Executor URL Allowlist Tests
- Lexical Fallback Ranking
- Live Executor URL Tests
- Shared Test Fixtures
- Result Store Internals
- In-Process Skill Host Stub
- Relevance Floor Tests
- Result Reference Resolution
- LangGraph Runtime State
- Invoke-Time URL Re-check Tests
- Executor URL Validation
- Fake Qdrant Test Double
- Result Handles and Metadata
- Agent Graph Compilation
- Service Entrypoint
- Fake Embedder Test Double
- Scripted Chat Model Internals
- Real Embedding Index Tests
- Lexical In-Domain Tests
- Result Store Errors
- Paged Result Reads
- Skill Selection Errors
- Qdrant Query Point Stub
- Recording HTTP Client Stub
- Echo Test HTTP Server
- Service Overview Doc
- Streaming Fallback Retry
- Browse Degradation Test
- Route Ordering Test
- Paraphrase Retrieval Test
- Browse Vector Leak Test
- Wired Test Fixture
- Service Package Name

## God Nodes (most connected - your core abstractions)
1. `ResultStore` - 41 edges
2. `HttpExecutor` - 32 edges
3. `executor_url()` - 28 edges
4. `SkillIndex` - 27 edges
5. `check_executor_url()` - 26 edges
6. `RunContext` - 26 edges
7. `auth()` - 26 edges
8. `call()` - 26 edges
9. `Dispatcher` - 24 edges
10. `lexical_search()` - 24 edges

## Surprising Connections (you probably didn't know these)
- `events()` --indirect_call--> `text()`  [INFERRED]
  agent_service/main.py → tests/conftest.py
- `client()` --uses--> `Base`  [INFERRED]
  tests/test_api.py → agent_service/db.py
- `stack()` --uses--> `Base`  [INFERRED]
  tests/test_live_stack.py → agent_service/db.py
- `test_a_loopback_skill_service_is_refused_in_strict_mode()` --calls--> `check_executor_url()`  [EXTRACTED]
  tests/test_live_executor_urls.py → agent_service/executor/urls.py
- `test_a_non_http_scheme_is_refused()` --calls--> `check_executor_url()`  [EXTRACTED]
  tests/test_live_executor_urls.py → agent_service/executor/urls.py

## Import Cycles
- None detected.

## Hyperedges (group relationships)
- **The three fixed meta-tools bound every turn** — back_services_agent_readme_fetch_tools, back_services_agent_readme_invoke_tool, back_services_agent_readme_tool_result, back_services_agent_readme_runcontext, back_services_agent_readme_langgraph_runtime [EXTRACTED 1.00]
- **Degraded paths when a backing service is absent** — back_services_agent_readme_derived_index, back_services_agent_readme_grpc_embedding_client, back_services_agent_readme_lexical_fallback, back_services_agent_readme_result_store, back_services_agent_readme_in_process_result_map, back_services_agent_readme_composition_root [EXTRACTED 1.00]
- **Skill registration to semantic retrieval pipeline** — back_services_agent_readme_skill_registration_endpoint, back_services_agent_readme_gateway_skill_routes, back_services_agent_readme_executor_url_allowlist, back_services_agent_readme_skill_examples_embedding, back_services_agent_readme_skillindex_rebuild, back_services_agent_readme_reindex_endpoint [INFERRED 0.85]

## Communities (48 total, 11 thin omitted)

### Community 0 - "Service Config, DB and API Routes"
Cohesion: 0.07
Nodes (71): _flag(), load(), Settings, add_turn(), create_workflow(), delete_workflow(), get_workflow(), init_db() (+63 more)

### Community 1 - "README Architecture Overview"
Cohesion: 0.06
Nodes (55): AGENT_DB_URL, POST /agent/invoke (non-streaming), POST /agent/stream (SSE), fetch_tools takes a list of independent queries (one embedding batch, one Qdrant round trip), Model-world capability drift, container.py composition root, Qdrant as derived index, executor_url checked twice (DNS re-resolution TOCTOU) (+47 more)

### Community 2 - "Fixed Meta-Tool Surface"
Cohesion: 0.07
Nodes (44): _as_json(), build_tools(), _fetch_tools(), Per-run state. One of these is created per request. ``discovered`` is the loop…, Find skills by describing the capability in natural language. Takes a list so…, Tool results are handed to the model as text. Returning the raw dict would make…, The three fixed tools, bound to this run's context., RunContext (+36 more)

### Community 3 - "Skill Discovery Index"
Cohesion: 0.07
Nodes (30): _merge_hits(), Collapse hits from several queries to the best score per distinct skill., Semantic search, degrading to lexical ranking if the index is down. The model's…, Derived semantic index over the skill registry (Qdrant)., _best_for(), _corroborated(), Lexical fallback for skill discovery. If Qdrant or the embedding gateway is…, Is there a real signal here, or one incidental shared word? The semantic index… (+22 more)

### Community 4 - "Composition Root and Embedding Client"
Cohesion: 0.07
Nodes (29): Container, What Qdrant actually holds, plus how it is configured. Reported from the index…, Inject a container (tests)., Regenerate the whole Qdrant index from the registry., Refresh one skill's points after a registry write. Returns 0 rather than…, set_container(), EmbedError, LLMClient (+21 more)

### Community 5 - "Skill Execution and Dispatch"
Cohesion: 0.09
Nodes (33): Executor, _matches(), Outcome, Any, RuntimeError, Resolve a ``skill_id`` to a real execution and run it. Two responsibilities…, A skill could not be resolved, validated or executed., One way of running a registered skill. (+25 more)

### Community 6 - "Live Stack Integration Tests"
Cohesion: 0.07
Nodes (29): big_payload(), _dead_embedder(), _discover(), _endpoint(), _FakeSkillServer, fixture, End-to-end check against the real Postgres, Qdrant and S3 (Garage). The unit…, Stand in for the embedding gateway, which is intentionally not running. (+21 more)

### Community 7 - "HTTP API Tests"
Cohesion: 0.09
Nodes (35): agent_service, agent_service_main, fastapi_testclient, executor_url(), The endpoint a test skill is registered at., auth(), The HTTP surface: registry CRUD, health, and the agent endpoints. The container…, A skill's name is a display label and need not equal its id. The client selects… (+27 more)

### Community 8 - "Skill Registry of Record"
Cohesion: 0.09
Nodes (21): Composition root: one lazily-built set of shared services. The service…, Base, Skill registry: the authoritative catalogue of Aurora's capabilities. Qdrant…, The skill registry of record. Qdrant is a *derived* index, never the registry:…, A skill as the rest of the service sees it., Canonical one-shot description used as a retrieval point. Examples carry the…, Model-facing shape: identity plus interface, never implementation., CRUD over the skill tables. The session factory is injectable so the registry… (+13 more)

### Community 9 - "HTTP Executor and Registry Tests"
Cohesion: 0.10
Nodes (23): build_container(), Construct the shared services, tolerating absent infrastructure., Dispatcher, HttpExecutor, Picks the executor for a record and runs it., Runs a skill that lives behind an HTTP endpoint. This is how a skill becomes…, A real container wired to real infrastructure, or a skip., stack() (+15 more)

### Community 10 - "Index Unit Tests"
Cohesion: 0.13
Nodes (24): hashlib, math, _index(), The derived Qdrant index and the lexical fallback., Build an index over fakes. ``min_score=0`` means "no floor" by default, so…, Nearest-neighbour search always returns something; the floor is what makes…, The floor has to reject coincidences, not genuine partial matches., One strong match must not be dragged under the floor by a weaker point for the… (+16 more)

### Community 11 - "Streaming and Scripted Model Tests"
Cohesion: 0.20
Nodes (19): Stream a run, surfacing tool activity alongside the text. Yields ``delta`` for…, stream_events(), drain(), BaseChatModel, A chat model that replays a fixed script, one message per turn. A real…, Streaming splits one call into several chunks; the client must not see the same…, Local models frequently cannot tool-call at all; that must not be fatal., ScriptedModel (+11 more)

### Community 12 - "Live Index Tests"
Cohesion: 0.10
Nodes (8): parametrize, The Qdrant index lifecycle with real embeddings. The unit suite in…, One skill owns many points. Returning it three times would spend the caller's…, The point of a rebuild is that a removed skill leaves nothing behind to be…, test_a_requested_capability_comes_back_first(), test_browse_drops_out_when_a_skill_is_deleted(), test_results_collapse_to_distinct_skills(), urllib_request

### Community 13 - "Result Store Tests"
Cohesion: 0.10
Nodes (5): The result store, and the ``$result`` reference that is its whole point., The memory fallback must not be a second-class citizen. Redis being unreachable…, S3 down plus a payload over the inline limit must still store, not silently…, test_a_large_result_falls_back_to_inline_when_s3_is_absent(), test_a_result_written_with_redis_down_is_still_readable()

### Community 14 - "Skill Pinning and Prompt Prep"
Cohesion: 0.15
Nodes (18): pin_skills(), _pinned_brief(), prepare_messages(), Append the pinned-skill brief to the system message, if any., Restrict a run to a caller-chosen skill subset. Pinned skills skip discovery:…, langchain_core_callbacks, langchain_core_language_models, langchain_core_outputs (+10 more)

### Community 15 - "Executor URL Allowlist Tests"
Cohesion: 0.20
Nodes (17): check_executor_url(), Validate an executor URL and return it normalised. Raises…, pytest, parametrize, The executor URL allowlist. ``executor_url`` is where the agent service sends…, A name with both a public and a private record would otherwise be judged on…, Whether or not a row exists says nothing about whether its URL is safe., test_a_missing_host_is_rejected() (+9 more)

### Community 16 - "Lexical Fallback Ranking"
Cohesion: 0.14
Nodes (16): lexical_search(), Best-effort ranking of skills against one or more queries., play some music' must not reach web-search through the 'some' in 'find me some…, A one-word query has nothing to corroborate with, so it is exempt -- otherwise…, The two shared words may land on the capability text or on an example, not only…, _Record, test_a_single_word_query_still_matches(), test_corroboration_can_come_from_any_of_the_records_texts() (+8 more)

### Community 17 - "Live Executor URL Tests"
Cohesion: 0.13
Nodes (16): agent_service_executor, http_server, echo_server(), fixture, The executor URL allowlist, exercised against the real resolver and a real HTTP…, The authoritative check is at the point of use. A URL accepted when it was…, A skill service on localhost is an ordinary development setup, and the guard…, The single highest-value SSRF target: a server that holds live cloud… (+8 more)

### Community 18 - "Shared Test Fixtures"
Cohesion: 0.15
Nodes (15): agent_service_registry, agent_service_results, sqlalchemy, sqlalchemy_orm, sqlalchemy_pool, context(), discover(), dispatcher() (+7 more)

### Community 19 - "Result Store Internals"
Cohesion: 0.21
Nodes (8): Content-addressed-ish store for skill output, scoped per user., Log a recurring infrastructure problem without flooding the log. A missing…, Line matches inside a result. Lets the model answer a targeted question about a…, ResultStore, test_reference_nesting_is_bounded(), test_results_expire(), test_s3_failure_is_warned_once_not_per_request(), test_the_fallback_still_enforces_ownership()

### Community 20 - "In-Process Skill Host Stub"
Cohesion: 0.14
Nodes (5): In-process stand-in for the service that a registered skill points at. Routing…, Minimal stand-in for httpx.Client, wired to a SkillHost., SkillHost, _StubHttpClient, text()

### Community 21 - "Relevance Floor Tests"
Cohesion: 0.21
Nodes (13): agent_service_index, _embed(), index(), fixture, The relevance floor is tuned against measured score distributions, not guessed…, The margin the default value depends on, asserted directly., test_every_in_domain_request_reaches_its_skill(), test_in_domain_requests_beat_the_floor_with_margin() (+5 more)

### Community 22 - "Result Reference Resolution"
Cohesion: 0.18
Nodes (12): _coerce(), _is_ref(), Any, ValueError, Undo :func:`normalise` when a reference is resolved for a skill., True for a bare ``{"$result": id}`` marker., Replace every ``{"$result": id}`` marker with the stored payload. Called by the…, First result id referenced by a tool call, for lineage tracking. (+4 more)

### Community 23 - "LangGraph Runtime State"
Cohesion: 0.14
Nodes (13): AgentState, _chunk_text(), LangGraph wiring for the agent. The graph shape is unchanged -- agent node,…, consume(), to_langchain_messages(), langchain_core_messages, langchain_core_tools, langgraph_graph (+5 more)

### Community 24 - "Invoke-Time URL Re-check Tests"
Cohesion: 0.16
Nodes (8): The authoritative check is at the point of use, not at registration., A hostname can resolve differently later than it did when it was registered,…, _record(), _RecordingClient, test_a_permitted_target_is_actually_requested(), test_a_refused_target_is_never_requested(), test_a_skill_with_no_url_still_fails_clearly(), test_a_url_that_became_forbidden_after_registration_is_refused()

### Community 25 - "Executor URL Validation"
Cohesion: 0.18
Nodes (11): _denied(), ExecutorUrlRejected, ValueError, Where a registered ``http`` skill is allowed to point. An ``executor_url`` is a…, The URL is not an acceptable skill executor target., _resolved_addresses(), ipaddress, IPv4Address (+3 more)

### Community 26 - "Fake Qdrant Test Double"
Cohesion: 0.17
Nodes (5): FakeQdrant, A floor at or above 1.0 would silently disable discovery entirely., The slice of the Qdrant client the index actually uses., _selector_ids(), test_the_shipped_default_floor_leaves_discovery_usable()

### Community 27 - "Result Handles and Metadata"
Cohesion: 0.24
Nodes (4): Store a skill's full output and return the handle the model sees., Record the index entry. ``inline is None`` means the body is in S3. The in-…, Return ``(meta_dict, inline_text_or_None)`` enforcing ownership., ResultMeta

### Community 28 - "Agent Graph Compilation"
Cohesion: 0.18
Nodes (10): build_graph(), Compile the agent loop. With no context the model is bound to nothing, which is…, Render a tool failure as something the model can act on. The message has to be…, run(), _tool_error(), Exception, The declaration prefix must stay byte-stable or the prompt cache dies., test_no_context_means_no_tools() (+2 more)

### Community 29 - "Service Entrypoint"
Cohesion: 0.22
Nodes (8): main(), client(), host(), fixture, test_invoke_without_a_provider_is_503(), explode(), test_stream_without_a_provider_is_503(), uvicorn

### Community 30 - "Fake Embedder Test Double"
Cohesion: 0.25
Nodes (6): FakeEmbedder, Normalise to length 1. Qdrant scores cosine similarity, so it returns values in…, Deterministic 'embeddings': one dimension per distinct word. Not semantically…, test_rebuild_reports_an_embedding_failure_rather_than_a_partial_index(), test_search_survives_an_embedding_outage(), _unit()

### Community 31 - "Scripted Chat Model Internals"
Cohesion: 0.25
Nodes (5): AIMessage, CallbackManagerForLLMRun, ChatGeneration, ChatResult, _tokens()

### Community 32 - "Real Embedding Index Tests"
Cohesion: 0.25
Nodes (6): _embed(), index(), fixture, A real index over real embeddings, rebuilt from scratch, dropped after., _Record, test_rebuilding_is_idempotent_rather_than_doubling()

### Community 33 - "Lexical In-Domain Tests"
Cohesion: 0.25
Nodes (6): The corroboration rule exists for exactly this: 'play some music' used to reach…, The minimum a record needs for both index paths., _Record, test_lexical_answers_nothing_for_a_nonsense_query(), test_lexical_answers_nothing_for_an_uninstalled_capability(), test_lexical_finds_every_in_domain_skill()

### Community 34 - "Result Store Errors"
Cohesion: 0.40
Nodes (4): Result store: large skill output, addressed by short handles., Unknown id, or an id owned by a different user., ResultNotFound, LookupError

### Community 36 - "Skill Selection Errors"
Cohesion: 0.50
Nodes (3): ValueError, A caller asked to pin skills that do not exist or are not active. Carries the…, SkillSelectionError

### Community 40 - "Service Overview Doc"
Cohesion: 0.67
Nodes (3): Aurora agent service, Runtime capability discovery (no skill list in prompt), /workflows conversation containers and turns transcript

## Knowledge Gaps
- **14 isolated node(s):** `aurora-agent`, `POST /agent/invoke (non-streaming)`, `/workflows conversation containers and turns transcript`, `AGENT_DB_URL`, `QDRANT_URL` (+9 more)
  These have ≤1 connection - possible missing edges or undocumented components. (Counts symbols only; 335 node(s) total have ≤1 connection when file, concept and rationale nodes are included.)
- **11 thin communities (<3 nodes) omitted from report** — run `graphify query` to explore isolated nodes.

## Suggested Questions
_Questions this graph is uniquely positioned to answer:_

- **Why does `Qdrant as derived index` connect `README Architecture Overview` to `Live Index Tests`?**
  _High betweenness centrality (0.111) - this node is a cross-community bridge._
- **Why does `SkillIndex` connect `Skill Discovery Index` to `Real Embedding Index Tests`, `Composition Root and Embedding Client`, `Live Stack Integration Tests`, `Skill Registry of Record`, `HTTP Executor and Registry Tests`, `Index Unit Tests`, `Live Index Tests`, `Relevance Floor Tests`, `Fake Qdrant Test Double`?**
  _High betweenness centrality (0.099) - this node is a cross-community bridge._
- **Why does `ResultStore` connect `Result Store Internals` to `Result Store Errors`, `Paged Result Reads`, `Fixed Meta-Tool Surface`, `Skill Execution and Dispatch`, `Composition Root and Embedding Client`, `HTTP API Tests`, `Skill Registry of Record`, `HTTP Executor and Registry Tests`, `Live Stack Integration Tests`, `Result Store Tests`, `Shared Test Fixtures`, `Result Reference Resolution`, `Result Handles and Metadata`?**
  _High betweenness centrality (0.089) - this node is a cross-community bridge._
- **Are the 2 inferred relationships involving `ResultStore` (e.g. with `Dispatcher` and `RunContext`) actually correct?**
  _`ResultStore` has 2 INFERRED edges - model-reasoned connections that need verification._
- **What connects `aurora-agent`, `POST /agent/invoke (non-streaming)`, `/workflows conversation containers and turns transcript` to the rest of the system?**
  _14 weakly-connected nodes found - possible documentation gaps or missing edges._
- **Should `Service Config, DB and API Routes` be split into smaller, more focused modules?**
  _Cohesion score 0.06869446343130553 - nodes in this community are weakly interconnected._
- **Should `README Architecture Overview` be split into smaller, more focused modules?**
  _Cohesion score 0.057912457912457915 - nodes in this community are weakly interconnected._
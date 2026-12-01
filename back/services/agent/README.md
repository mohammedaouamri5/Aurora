# Aurora agent service

FastAPI service for Aurora's agentic side. The model does not have the skill
list in its prompt: it **discovers capabilities at runtime** through three fixed
meta-tools, invokes what it finds, and passes large results between skills by
handle instead of through the conversation.

The service ships with **no capabilities of its own**. Every skill is an HTTP
endpoint declared in the registry of record, so a fresh database means
`fetch_tools` honestly finds nothing and the model says so. Adding a capability
is a `POST /skills`, not a code change here.

## How a run works

The model is given exactly three tools, in a fixed order, and nothing else:

| tool | purpose |
|---|---|
| `fetch_tools(queries)` | describe the capabilities you need; returns matching skills with their input/output interface |
| `invoke_tool(skill_id, arguments)` | run one discovered skill; returns a **handle**, not the output |
| `tool_result(result_id)` | read a stored result back, optionally paged |

`fetch_tools` takes a *list* of queries because they are independent
capabilities: `["age of the US president", "2"]` is two questions, and costs one
embedding batch plus one Qdrant round trip.

A typical chain:

```
user → fetch_tools(["find current news about X"])
     → invoke_tool(web-search, {q: "X"})        → {"result_id": "a1b2c3d4e5f6"}
     → invoke_tool(summarizer, {"text": {"$result": "a1b2c3d4e5f6"}})
     → tool_result(a1b2c3d4e5f6)                → short summary
```

The `$result` marker is expanded by the executor *before* the skill is called, so
the 20 KB article goes result-store → summarizer directly and never occupies the
context window.

## Layout

```
agent_service/
  main.py        routes, system prompt, SSE streaming
  runtime.py     the agent loop, the three tools bound every turn
  tools.py       the meta-tools, RunContext, the $result key
  container.py   composition root; every dependency degrades rather than blocks
  registry/      Postgres registry of record (skills, skill_examples)
  index/         Qdrant derived index + lexical fallback
  results/       result cache: Redis + S3, in-process fallback
  executor/      skill_id -> endpoint, and the executor-URL allowlist
  llmclient.py   gRPC embedding client
```

## Design decisions worth knowing

**Qdrant is a derived index, not the registry.** Postgres holds the rows; Qdrant
is rebuilt from them by `SkillIndex.rebuild`. A hand-edited index entry with no
executable behind it is therefore not representable.

**A skill is an endpoint, not source code.** `runtime_type` is `http` and an
`executor_url` is required; there is no in-process runtime to register against,
because a row can only name an address, never define behaviour. The model only
ever supplies a `skill_id`; it never supplies code, a path or an address. That is
the security boundary, and it is now a single rule rather than a pair of them.

**Nothing is seeded at startup.** The registry is the only source of
capabilities and it starts empty. That is deliberate: a built-in inserted behind
the registry's back would be a capability in the model world that no executor,
no audit and no `GET /skills` agrees exists — the exact drift the registry of
record exists to prevent.

**`executor_url` is checked twice.** At registration, and again immediately
before the request — because the check resolves DNS, and a name that pointed
somewhere permitted when registered can point somewhere forbidden later. Link-local
and cloud-metadata targets are refused unconditionally; private targets are
allowed by default, since internal skill services normally live on a private
network. Set `HTTP_ALLOW_PRIVATE_TARGETS=0` for public-only executors.

**Vector search has no notion of "nothing matched".** Without a relevance floor
(`SKILL_MIN_SCORE`, default 0.45) a nonsense query returns the nearest neighbour
and reads as a confident recommendation. The floor is what lets `fetch_tools`
honestly say no skill matched. The lexical fallback cannot use a numeric floor —
over the same queries genuine requests score 0.44–1.00 and out-of-domain
0.00–0.40, so any threshold tight enough to reject the false positives also starts
rejecting real ones. It requires two agreeing words instead, with single-word
queries exempt.

**Nothing blocks startup.** No LLM gateway or Qdrant → lexical discovery. No Redis
or S3 → in-process result map. A failed rebuild raises rather than leaving a
half-written collection.

## Adding a skill

Write the skill as any HTTP service that accepts a JSON body and returns JSON or
text, then declare it. Nothing in this repository changes.

```sh
curl -X POST localhost:50101/skills \
  -H 'X-Aurora-User-Id: u1' -H 'Content-Type: application/json' -d '{
    "skill_id": "web-search",
    "name": "Web search",
    "description": "Search the web and return ranked results.",
    "executor_url": "http://search.internal:8080/search",
    "input_schema": {
      "type": "object",
      "properties": {"q": {"type": "string"}},
      "required": ["q"]
    },
    "examples": ["search the web for a topic", "look up current information"]
  }'
```

The agent POSTs the validated arguments to `executor_url` and stores the
response as a result. `examples` are the phrasings a user might type — they are
what gets embedded, so a skill with vague examples is one the model will
struggle to find however good its description reads. After registering, rebuild
retrieval with `POST /skills/reindex` if the skill did not land in the index.

## Endpoints

| endpoint | method | notes |
|---|---|---|
| `/health` | GET | liveness, skill count, index status |
| `/skills` | GET | every skill's `skill_id`, name, description, tags |
| `/skills/{id}` | GET | one skill with its interface and phrasings |
| `/skills` | POST | register or update a skill |
| `/skills/{id}` | DELETE | deprecate (soft) |
| `/skills/reindex` | POST | rebuild the Qdrant index |
| `/workflows` | GET, POST | conversation containers |
| `/workflows/{id}/turns` | GET | transcript |
| `/agent/invoke` | POST | run the graph, non-streaming |
| `/agent/stream` | POST | run the graph, SSE |

**Registering a skill needs an operator, not just a user.** An `executor_url` is
a destination the agent service will POST to on demand, and with the permissive
private-target default, letting any authenticated user post one hands them the
ability to aim the agent at hosts it can reach and read the answer back as tool
output. Note that `back/services/gateway/main.go:135-145` currently routes
`POST /skills`, `DELETE /skills/{id}` and `POST /skills/reindex` behind a plain
user JWT with no role check — so today the guard is the URL allowlist, not the
route. If registration should be operator-only, add the role check at the
gateway (or drop those routes from it) before exposing this service to anyone
else. `HTTP_ALLOW_PRIVATE_TARGETS=0` narrows the blast radius in the meantime.

## Run

```sh
python -m venv .venv
.venv/bin/pip install -e "../../shared/gen/python"
.venv/bin/pip install -e ".[dev]"
.venv/bin/python -m agent_service    # uvicorn on :50101 (AGENT_PORT)
```

### Environment

| variable | default | purpose |
|---|---|---|
| `AGENT_DB_URL` | local Postgres on :6500 | registry of record |
| `QDRANT_URL` | `http://localhost:6333` | derived semantic index |
| `LLM_ADDR` | `localhost:50053` | gRPC embedding client |
| `SKILL_SEARCH_LIMIT` | `5` | skills returned per `fetch_tools` |
| `SKILL_MIN_SCORE` | `0.45` | relevance floor |
| `RESULT_TTL` | `3600` | result cache lifetime |
| `RESULT_INLINE_LIMIT` | `8192` | above this, payloads go to S3 |
| `RESULT_MAX_REF_DEPTH` | `8` | `$result` chain depth |
| `HTTP_SKILL_TIMEOUT` | `30` | seconds for an `http` skill |
| `HTTP_ALLOW_PRIVATE_TARGETS` | `1` | `0` forbids private/loopback executors |
| `SKILL_INDEX_COLLECTION` | `skill_index` | Qdrant collection name |

## Tests

```sh
.venv/bin/python -m pytest -q                    # everything
.venv/bin/python -m pytest -q -m "not integration"   # hermetic only
```

The default run is hermetic: the registry is SQLite, the result store is
in-process, and the index and embedder are fakes. Nothing needs to be running.

Tests marked `integration` talk to real infrastructure and skip themselves when
it is absent:

| file | needs |
|---|---|
| `test_live_stack.py` | Postgres, S3 (Redis and the LLM gateway deliberately *not* required) |
| `test_live_index.py` | Qdrant + a real embedding model |
| `test_relevance_floor.py` | the above, to confirm the score bands the floor assumes |
| `test_live_executor_urls.py` | a real DNS resolver and a real loopback server |

`test_live_stack.py` also pins the degraded paths: discovery with no embedder, a
rebuild that fails without leaving a partial collection, and writes that still
succeed with Redis down.

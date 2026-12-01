"""Composition root: one lazily-built set of shared services.

The service registers no skills of its own. Every capability is an HTTP endpoint
in the registry of record, so a freshly started agent has an empty registry,
``fetch_tools`` finds nothing, and the model is told it has no capabilities
rather than being handed a fixed list. Adding a capability is a ``POST /skills``,
not a code change here.

Qdrant, Redis and S3 (Garage) are all optional. The agent must still start and
still serve ``/skills`` and a plain conversation when they are down, so every
dependency degrades rather than blocks startup:

* no LLM gateway  -> no semantic index, discovery falls back to lexical
* no Qdrant       -> same fallback
* no Redis/S3     -> results held in a bounded in-process map

Importing this module also registers the skill tables on the shared SQLAlchemy
metadata, which has to happen before ``init_db()`` runs.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass

from .config import settings
from .executor import Dispatcher, HttpExecutor, ProcessExecutor
from .index import IndexUnavailable, SearchHit, SkillIndex, lexical_search
from .llmclient import EmbedError, LLMClient
from .permissions import GrantStore, PermissionManager
from .registry import PROCESS_RUNTIME_TYPES, Registry
from .registry import store as registry_store  # noqa: F401  (table registration)
from .results import ResultStore
from .sandbox import ExecLimits, SandboxProbe, SandboxRunner, run_probe

log = logging.getLogger("aurora-agent.container")


def _merge_hits(hits: list[SearchHit], limit: int) -> list[SearchHit]:
    """Collapse hits from several queries to the best score per distinct skill."""
    best: dict[str, SearchHit] = {}
    for hit in hits:
        current = best.get(hit.skill_id)
        if current is None or hit.score > current.score:
            best[hit.skill_id] = hit
    return sorted(best.values(), key=lambda h: h.score, reverse=True)[:limit]


@dataclass
class Container:
    registry: Registry
    results: ResultStore
    dispatcher: Dispatcher
    index: SkillIndex | None
    #: Consent decisions and the sandbox report are optional on the dataclass so
    #: the many tests that only need discovery/execution can keep constructing a
    #: container without them. The production builder always fills both in.
    permissions: PermissionManager | None = None
    sandbox: SandboxProbe | None = None

    # ---- discovery --------------------------------------------------------

    def discover(self, queries: list[str], limit: int) -> list[SearchHit]:
        """Semantic search, degrading to lexical ranking if the index is down.

        The model's only route to a skill. A failed search must not read as
        "Aurora has no capabilities", so there is always an answer.
        """
        if self.index is not None:
            try:
                hits: list[SearchHit] = []
                for query in queries:
                    hits.extend(self.index.search(query, limit))
                if hits:
                    return _merge_hits(hits, limit)
                log.info("semantic search returned nothing; trying lexical")
            except (IndexUnavailable, EmbedError) as exc:
                log.warning("semantic discovery unavailable (%s); lexical fallback", exc)
            except Exception as exc:  # qdrant raises a wide family of errors
                log.warning("semantic discovery failed (%s); lexical fallback", exc)
        return lexical_search(self.registry.list(), queries, limit)

    # ---- index maintenance ------------------------------------------------

    def rebuild_index(self) -> int:
        """Regenerate the whole Qdrant index from the registry."""
        if self.index is None:
            raise RuntimeError("skill index is not enabled (Qdrant unreachable)")
        return self.index.rebuild(self.registry.list())

    def reindex_skill(self, skill_id: str) -> int:
        """Refresh one skill's points after a registry write.

        Returns 0 rather than raising when the index is off: registration must
        still succeed with Qdrant down, and the index is rebuilt wholesale later.
        """
        if self.index is None:
            return 0
        record = self.registry.get(skill_id)
        if record is None:
            return 0
        return self.index.upsert_skill(record)

    def drop_from_index(self, skill_id: str) -> None:
        if self.index is not None:
            self.index.delete_skill(skill_id)

    def browse_index(self) -> dict:
        """What Qdrant actually holds, plus how it is configured.

        Reported from the index rather than the registry on purpose: the two can
        disagree, and only the index decides what the model is able to find.
        """
        if self.index is None:
            return {
                "available": False,
                "collection": None,
                "min_score": None,
                "point_count": 0,
                "skills": [],
            }
        return {
            "available": True,
            "collection": self.index.collection,
            "min_score": self.index.min_score,
            "point_count": self.index.count(),
            "skills": self.index.browse(),
        }

    def health(self) -> dict:
        return {
            "skills": len(self.registry.list()),
            "index_points": self.index.count() if self.index is not None else 0,
            "index_enabled": self.index is not None,
            "sandbox": self.sandbox.as_dict() if self.sandbox is not None else None,
        }


_CONTAINER: Container | None = None


def build_container() -> Container:
    """Construct the shared services, tolerating absent infrastructure."""
    registry = Registry()

    results = ResultStore(
        redis_url=settings.redis_url,
        backend=settings.result_backend,
        ttl=settings.result_ttl,
        inline_limit=settings.result_inline_limit,
        bucket=settings.result_bucket,
        s3_endpoint=settings.s3_endpoint,
        s3_access_key=settings.s3_access_key,
        s3_secret_key=settings.s3_secret_key,
        s3_use_ssl=settings.s3_use_ssl,
    )

    llm = LLMClient(settings.llm_addr)

    # Consent decisions are read at invoke time; the store is the persistence
    # half, the manager the in-memory session half.
    permissions = PermissionManager(GrantStore())

    # The sandbox probe runs once, here, so an unsupported host is a startup
    # fact rather than a surprise at the first invocation. It never blocks
    # startup: the mode it reports is what decides whether process skills run.
    sandbox = run_probe()
    limits = ExecLimits(
        mem_mb=settings.exec_mem_limit_mb,
        fsize_mb=settings.exec_fsize_mb,
        nofile=settings.exec_nofile,
        stdout_bytes=settings.exec_max_stdout_bytes,
        stderr_bytes=settings.exec_max_stderr_bytes,
        max_concurrent=settings.exec_max_concurrent,
    )
    runner = SandboxRunner(sandbox, limits=limits)
    process_executor = ProcessExecutor(
        runner,
        base_dir=settings.skill_exec_base,
        python_bin=settings.skill_python_bin,
        go_bin=settings.skill_go_bin,
        default_timeout=settings.exec_skill_timeout,
        limits=limits,
    )

    executors: dict = {
        "http": HttpExecutor(
            timeout=settings.http_skill_timeout,
            allow_private_targets=settings.http_allow_private_targets,
        ),
    }
    for runtime_type in PROCESS_RUNTIME_TYPES:
        # One executor, shared by every process runtime: a new runtime cannot
        # arrive with a different execution path.
        executors[runtime_type] = process_executor

    dispatcher = Dispatcher(
        executors=executors,
        results=results,
        max_ref_depth=settings.result_max_ref_depth,
        permissions=permissions,
    )

    index: SkillIndex | None = None
    try:
        from qdrant_client import QdrantClient

        client = QdrantClient(url=settings.qdrant_url, timeout=3.0)
        index = SkillIndex(
            client,
            llm.embed,
            collection=settings.qdrant_collection,
            min_score=settings.skill_min_score,
        )
    except Exception as exc:
        log.warning("Qdrant unreachable at %s (%s); lexical discovery only", settings.qdrant_url, exc)
        index = None

    container = Container(
        registry=registry,
        results=results,
        dispatcher=dispatcher,
        index=index,
        permissions=permissions,
        sandbox=sandbox,
    )

    # Nothing is seeded, deliberately. The registry is the only source of
    # capabilities and it starts empty, so every skill a run can use is one an
    # operator registered and `fetch_tools` found at runtime. Silently inserting
    # built-ins here would put capabilities in the model world that no executor
    # and no audit knows about -- the exact failure this registry exists to
    # prevent.
    try:
        count = len(registry.list())
    except Exception as exc:
        # No database: the agent can still answer, it just cannot discover.
        log.warning("skill registry unavailable: %s", exc)
    else:
        log.info("skill registry holds %d registered skill(s)", count)

    return container


def container() -> Container:
    global _CONTAINER
    if _CONTAINER is None:
        _CONTAINER = build_container()
    return _CONTAINER


def set_container(instance: Container | None) -> None:
    """Inject a container (tests)."""
    global _CONTAINER
    _CONTAINER = instance

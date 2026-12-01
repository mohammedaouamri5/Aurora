import os
from dataclasses import dataclass

# Qdrant collection holding the derived skill index. Never the registry of
# record: it is rebuilt from the ``skills``/``skill_examples`` tables.
SKILL_INDEX_COLLECTION = "skill_index"


def _flag(name: str, default: str) -> bool:
    return os.environ.get(name, default).lower() not in ("0", "false", "no", "off")


def _csv(name: str, default: str) -> tuple[str, ...]:
    raw = os.environ.get(name) or default
    return tuple(part.strip() for part in raw.split(",") if part.strip())


@dataclass(frozen=True)
class Settings:
    ollama_base_url: str
    ollama_model: str
    # What the model picker offers. An operator-curated allowlist rather than a
    # live query of Ollama: every model listed here must support the `tools`
    # capability, because the runtime binds three StructuredTools on every turn
    # and a model that cannot call them fails late and quietly. Ollama's
    # /api/tags does not report that capability, so the allowlist is the only
    # place the requirement can actually be stated.
    available_models: tuple[str, ...]
    db_url: str
    port: int
    # LLM gateway -- embeddings for skill discovery go through it, never
    # straight to Ollama (goal §25).
    llm_addr: str
    # Qdrant semantic skill index.
    qdrant_url: str
    qdrant_collection: str
    # Result store for large skill output.
    # The service ships no capabilities: every skill is an HTTP endpoint an
    # operator registers, so there is nothing here to configure a built-in.
    result_backend: str
    redis_url: str
    s3_endpoint: str
    s3_access_key: str
    s3_secret_key: str
    s3_use_ssl: bool
    result_bucket: str
    result_ttl: int
    result_inline_limit: int
    result_read_chunk: int
    result_max_ref_depth: int
    skill_search_limit: int
    skill_min_score: float
    http_skill_timeout: float
    http_allow_private_targets: bool
    # Sandboxed process skills. ``SKILL_EXEC_BASE`` is the trusted root that
    # holds one directory per skill; entrypoints are relative to it and can
    # never escape it. Process execution is refused outright unless the sandbox
    # prerequisites hold, unless an operator explicitly disables the requirement.
    skill_exec_base: str
    skill_python_bin: str
    skill_go_bin: str
    sandbox_required: bool
    sandbox_bwrap_bin: str
    exec_skill_timeout: float
    exec_mem_limit_mb: int
    exec_fsize_mb: int
    exec_nofile: int
    exec_max_stdout_bytes: int
    exec_max_stderr_bytes: int
    exec_max_concurrent: int


def load() -> Settings:
    return Settings(
        ollama_base_url=os.environ.get("OLLAMA_BASE_URL", "http://localhost:11434"),
        ollama_model=os.environ.get("OLLAMA_MODEL", "qwen3:0.6b"),
        # Defaults to the single configured model so the picker is never empty
        # and an unset OLLAMA_MODELS cannot widen what a run may reach.
        available_models=_csv("OLLAMA_MODELS", os.environ.get("OLLAMA_MODEL", "qwen3:0.6b")),
        db_url=os.environ.get(
            "AGENT_DB_URL",
            "postgresql+psycopg://postgres:password1234@localhost:6500/Aurora",
        ),
        port=int(os.environ.get("AGENT_PORT", "50101")),
        llm_addr=os.environ.get("LLM_ADDR", "localhost:50053"),
        qdrant_url=os.environ.get("QDRANT_URL", "http://localhost:6333"),
        qdrant_collection=os.environ.get("SKILL_INDEX_COLLECTION", SKILL_INDEX_COLLECTION),
        result_backend=os.environ.get(
            "RESULT_BACKEND", "s3" if _flag("RESULT_S3_ENABLED", "1") else "memory"
        ),
        redis_url=os.environ.get("REDIS_URL", "redis://localhost:6379/0"),
        s3_endpoint=os.environ.get("S3_ENDPOINT", "localhost:3900"),
        s3_access_key=os.environ.get("S3_ACCESS_KEY", "GKauroradevaccesskey00001"),
        s3_secret_key=os.environ.get(
            "S3_SECRET_KEY",
            "auroradevsecretkey00000000000000000000000000000000000000000000000000001",
        ),
        s3_use_ssl=_flag("S3_API_USE_SSL", "0"),
        result_bucket=os.environ.get("RESULT_BUCKET", "result-cache"),
        result_ttl=int(os.environ.get("RESULT_TTL", "3600")),
        result_inline_limit=int(os.environ.get("RESULT_INLINE_LIMIT", "8192")),
        result_read_chunk=int(os.environ.get("RESULT_READ_CHUNK", "2000")),
        result_max_ref_depth=int(os.environ.get("RESULT_MAX_REF_DEPTH", "8")),
        skill_search_limit=int(os.environ.get("SKILL_SEARCH_LIMIT", "5")),
        skill_min_score=float(os.environ.get("SKILL_MIN_SCORE", "0.45")),
        http_skill_timeout=float(os.environ.get("HTTP_SKILL_TIMEOUT", "30")),
        # Skill executors normally live on a private network, so private targets
        # are allowed. Set to 0 when executors are expected on public addresses
        # only. Link-local and cloud-metadata targets are refused regardless.
        http_allow_private_targets=_flag("HTTP_ALLOW_PRIVATE_TARGETS", "1"),
        # Sandboxed process skills. Fail closed: with SANDBOX_REQUIRED=1 (the
        # default) a host without bubblewrap, user namespaces and Landlock
        # refuses to run process skills rather than running them unsandboxed.
        skill_exec_base=os.environ.get("SKILL_EXEC_BASE", "/var/lib/aurora/skills"),
        skill_python_bin=os.environ.get("SKILL_PYTHON_BIN", "/usr/bin/python3"),
        skill_go_bin=os.environ.get("SKILL_GO_BIN", "/usr/bin/go"),
        sandbox_required=_flag("SANDBOX_REQUIRED", "1"),
        sandbox_bwrap_bin=os.environ.get("SANDBOX_BWRAP_BIN", "/usr/bin/bwrap"),
        exec_skill_timeout=float(os.environ.get("EXEC_SKILL_TIMEOUT", "30")),
        exec_mem_limit_mb=int(os.environ.get("EXEC_MEM_LIMIT_MB", "2048")),
        exec_fsize_mb=int(os.environ.get("EXEC_FSIZE_MB", "64")),
        exec_nofile=int(os.environ.get("EXEC_NOFILE", "256")),
        exec_max_stdout_bytes=int(os.environ.get("EXEC_MAX_STDOUT_BYTES", str(1024 * 1024))),
        exec_max_stderr_bytes=int(os.environ.get("EXEC_MAX_STDERR_BYTES", str(256 * 1024))),
        exec_max_concurrent=int(os.environ.get("EXEC_MAX_CONCURRENT", "4")),
    )


settings = load()

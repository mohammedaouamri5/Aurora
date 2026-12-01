"""Result store: the reason large skill output never reaches the model.

A skill's return value can be arbitrarily large. Passing it through the
transcript would spend the context window on data the model only needs to
*route*, so instead:

* ``<invoke-tool>`` writes the full output here and returns a short handle
  (``result_id``) -- a few tokens.
* A later tool call passes ``{"$result": "abc123"}`` where a value is expected.
  The executor resolves that reference *before* invoking the skill, so the
  payload travels straight from the result store into the skill and never
  through a message.
* ``<tool-result>`` reads a slice (or greps) when the *model* genuinely needs
  to see part of it, with paging so a read cannot itself blow the context.

Redis holds the index plus small payloads inline; S3 (Garage) holds blobs past a
threshold. Both are optional: with neither reachable the store degrades to a
bounded in-process map, which keeps tests and local runs working without infra.
"""

from __future__ import annotations

import io
import json
import logging
import time
import uuid
from dataclasses import asdict, dataclass, replace
from typing import Any

log = logging.getLogger("aurora-agent.results")

# A single-key marker a model writes to reference a stored result. Deliberately
# not "$ref": that name collides with JSON Schema and means something else
# everywhere else in the stack.
RESULT_REF_KEY = "$result"

# Cap on what one reference may expand to, so a huge result cannot be pulled
# into a skill that asked for it by accident.
MAX_RESOLVE_BYTES = 8 * 1024 * 1024


class ResultNotFound(LookupError):
    """Unknown id, or an id owned by a different user."""


class ResultCycle(ValueError):
    """A result references itself, directly or through a chain."""


class ResultTooDeep(ValueError):
    """Reference nesting exceeded the configured limit."""


@dataclass(frozen=True)
class ResultMeta:
    result_id: str
    skill_id: str
    owner_id: str
    content_type: str
    size: int
    created_at: float
    parent_id: str | None = None
    input_summary: str = ""
    # Where the body ended up: "inline" (Redis, with the index), "blob" (past the
    # inline limit, so S3 holds the body and Redis only the pointer) or "memory"
    # (no Redis, so the bounded in-process fallback holds it). Recorded because
    # "the result was stored" is otherwise the one step of a run nobody can
    # account for -- a stored result that outlived its TTL, or one that only ever
    # existed in a process that has since restarted, look identical without it.
    storage: str = "inline"

    def to_ref(self) -> dict:
        return {RESULT_REF_KEY: self.result_id}


@dataclass(frozen=True)
class ResultSlice:
    meta: ResultMeta
    content: str
    offset: int
    truncated: bool
    next_offset: int | None

    def to_payload(self) -> dict:
        return {
            "result_id": self.meta.result_id,
            "skill_id": self.meta.skill_id,
            "content_type": self.meta.content_type,
            "content": self.content,
            "offset": self.offset,
            "total_size": self.meta.size,
            "truncated": self.truncated,
            "next_offset": self.next_offset,
        }


def normalise(content: Any) -> tuple[str, str]:
    """Return ``(text, content_type)`` for any skill return value."""
    if isinstance(content, str):
        return content, "text/plain"
    if isinstance(content, (dict, list, tuple)):
        return json.dumps(content, ensure_ascii=False, default=str), "application/json"
    if content is None:
        return "", "text/plain"
    return str(content), "text/plain"


def _coerce(text: str, content_type: str) -> Any:
    """Undo :func:`normalise` when a reference is resolved for a skill."""
    if content_type == "application/json":
        try:
            return json.loads(text)
        except (ValueError, TypeError):
            return text
    return text


def _is_ref(value: Any) -> bool:
    """True for a bare ``{"$result": id}`` marker."""
    return isinstance(value, dict) and len(value) == 1 and RESULT_REF_KEY in value


class ResultStore:
    """Content-addressed-ish store for skill output, scoped per user."""

    def __init__(
        self,
        *,
        redis_url: str = "redis://localhost:6379/0",
        backend: str = "memory",
        ttl: int = 3600,
        inline_limit: int = 8192,
        bucket: str = "result-cache",
        s3_endpoint: str = "localhost:3900",
        s3_access_key: str = "GKauroradevaccesskey00001",
        s3_secret_key: str = (
            "auroradevsecretkey00000000000000000000000000000000000000000000000000001"
        ),
        s3_use_ssl: bool = False,
        memory_max_entries: int = 256,
    ):
        self.ttl = ttl
        self.inline_limit = inline_limit
        self.bucket = bucket
        self.backend = backend
        self._redis_url = redis_url
        self._s3_endpoint = s3_endpoint
        self._s3_access_key = s3_access_key
        self._s3_secret_key = s3_secret_key
        self._s3_use_ssl = s3_use_ssl
        self._memory_max_entries = memory_max_entries

        self._redis = None
        self._s3 = None
        self._redis_ready = False
        self._s3_ready = False
        self._warned: set[str] = set()
        # Fallback storage: {result_id: (expires_at, inline_text, meta, in_blob)}
        self._memory: dict[str, tuple[float, str, dict, bool]] = {}

    # ---- backends ---------------------------------------------------------

    def _warn_once(self, key: str, message: str, *args) -> None:
        """Log a recurring infrastructure problem without flooding the log.

        A missing Redis is not a per-request error: it is one fact about the
        deployment, so it gets said once and then the store degrades quietly.
        """
        if key not in self._warned:
            self._warned.add(key)
            log.warning(message, *args)

    def _client_redis(self):
        if self.backend == "memory":
            return None
        if self._redis is None:
            try:
                import redis

                self._redis = redis.Redis.from_url(self._redis_url, socket_timeout=2.0)
            except Exception as exc:
                self._warn_once("redis", "result store: redis unavailable (%s)", exc)
                self._redis = False
        return self._redis or None

    def _client_s3(self):
        if self.backend == "memory":
            return None
        if self._s3 is None:
            try:
                from minio import Minio

                self._s3 = Minio(
                    self._s3_endpoint,
                    access_key=self._s3_access_key,
                    secret_key=self._s3_secret_key,
                    secure=self._s3_use_ssl,
                )
                if not self._s3.bucket_exists(self.bucket):
                    self._s3.make_bucket(self.bucket)
            except Exception as exc:
                self._warn_once("s3", "result store: s3 unavailable (%s)", exc)
                self._s3 = False
        return self._s3 or None

    def _key(self, result_id: str) -> str:
        return f"aurora:result:{result_id}"

    def _blob_key(self, result_id: str) -> str:
        return f"results/{result_id}"

    # ---- writes -----------------------------------------------------------

    def put(
        self,
        content: Any,
        *,
        skill_id: str,
        owner_id: str,
        parent_id: str | None = None,
        input_summary: str = "",
    ) -> ResultMeta:
        """Store a skill's full output and return the handle the model sees."""
        text, content_type = normalise(content)
        size = len(text.encode("utf-8"))
        result_id = uuid.uuid4().hex[:12]
        meta = ResultMeta(
            result_id=result_id,
            skill_id=skill_id,
            owner_id=owner_id,
            content_type=content_type,
            size=size,
            created_at=time.time(),
            parent_id=parent_id,
            input_summary=input_summary[:200],
        )

        if size > self.inline_limit and self.backend != "memory":
            in_blob = self._put_blob(result_id, text)
        else:
            in_blob = False
        # Decided before the index write so the stored meta carries it. The tier
        # is "inline" whenever a Redis client exists: a Redis write that then
        # fails is downgraded to the in-process map inside _put_index, which is a
        # degraded store rather than a different location for this result.
        storage = "blob" if in_blob else ("inline" if self._client_redis() else "memory")
        meta = replace(meta, storage=storage)
        self._put_index(result_id, meta, None if in_blob else text)
        return meta

    def _put_index(self, result_id: str, meta: ResultMeta, inline: str | None) -> None:
        """Record the index entry. ``inline is None`` means the body is in S3.

        The in-process fallback keeps the same ``blob`` flag rather than
        flattening the body to "": when Redis is down but S3 is up, the
        payload is genuinely in the blob store, and a fallback entry claiming
        the body was inline would make every large result read back empty.
        """
        in_blob = inline is None
        client = self._client_redis()
        if client is None:
            self._memory_put(result_id, meta, inline, in_blob)
            return
        try:
            client.set(
                self._key(result_id), json.dumps({"meta": asdict(meta), "blob": in_blob}), ex=self.ttl
            )
            if inline is not None:
                client.set(
                    f"{self._key(result_id)}:body", inline.encode("utf-8"), ex=self.ttl
                )
        except Exception as exc:
            self._warn_once("redis-write", "result store: redis write failed (%s)", exc)
            self._memory_put(result_id, meta, inline, in_blob)

    def _put_blob(self, result_id: str, text: str) -> bool:
        client = self._client_s3()
        if client is None:
            return False
        payload = text.encode("utf-8")
        try:
            client.put_object(
                self.bucket,
                self._blob_key(result_id),
                io.BytesIO(payload),
                len(payload),
                content_type="application/octet-stream",
            )
            return True
        except Exception as exc:
            self._warn_once("s3-write", "result store: s3 write failed (%s)", exc)
            return False

    def _memory_put(
        self, result_id: str, meta: ResultMeta, payload: str | None, in_blob: bool
    ) -> None:
        now = time.time()
        expired = [k for k, (exp, _, _, _) in self._memory.items() if exp <= now]
        for key in expired:
            self._memory.pop(key, None)
        while len(self._memory) >= self._memory_max_entries:
            self._memory.pop(next(iter(self._memory)), None)
        self._memory[result_id] = (now + self.ttl, payload or "", asdict(meta), in_blob)

    # ---- reads ------------------------------------------------------------

    def _load(self, result_id: str, owner_id: str) -> tuple[dict, str | None]:
        """Return ``(meta_dict, inline_text_or_None)`` enforcing ownership."""
        client = self._client_redis()
        record: dict | None = None
        if client is not None:
            try:
                raw = client.get(self._key(result_id))
                record = json.loads(raw) if raw is not None else None
            except Exception as exc:
                self._warn_once("redis-read", "result store: redis read failed (%s)", exc)
                record = None

        if record is None:
            # Either redis has no entry or it is unreachable and this result was
            # written to the in-process fallback.
            entry = self._memory.get(result_id)
            if entry is not None and entry[0] > time.time():
                # The fallback path is not exempt from ownership: without this
                # check, a memory-backed deployment would let any user read any
                # result simply because redis happened to be down.
                if entry[2].get("owner_id") != owner_id:
                    raise ResultNotFound(result_id)
                # Honour the blob flag, so a result whose body made it to S3
                # is still read from S3 when redis is the part that is down.
                return entry[2], None if entry[3] else entry[1]
            raise ResultNotFound(result_id)

        meta = record["meta"]
        if meta.get("owner_id") != owner_id:
            # Deliberately identical to an unknown id: a result id must not be
            # usable to probe another user's stored data.
            raise ResultNotFound(result_id)
        if record.get("blob"):
            return meta, None
        body = client.get(f"{self._key(result_id)}:body")
        return meta, (body or b"").decode("utf-8")

    def _full_text(self, result_id: str, owner_id: str) -> str:
        meta, inline = self._load(result_id, owner_id)
        if inline is not None:
            return inline
        client = self._client_s3()
        if client is None:
            raise ResultNotFound(result_id)
        try:
            resp = client.get_object(self.bucket, self._blob_key(result_id))
            try:
                data = resp.read()
            finally:
                resp.close()
                resp.release_conn()
        except Exception as exc:
            self._warn_once("s3-read", "result store: s3 read failed (%s)", exc)
            raise ResultNotFound(result_id) from exc
        return data.decode("utf-8") if data else ""

    def meta(self, result_id: str, owner_id: str) -> ResultMeta:
        meta_dict, _ = self._load(result_id, owner_id)
        return ResultMeta(**meta_dict)

    def read(
        self, result_id: str, owner_id: str, *, offset: int = 0, limit: int | None = None
    ) -> ResultSlice:
        """Read a window of a result. Paging is what keeps a read from
        reintroducing the context problem this store exists to solve."""
        text = self._full_text(result_id, owner_id)
        meta = self.meta(result_id, owner_id)
        total = len(text)
        start = max(0, min(offset, total))
        end = total if limit is None else min(start + max(0, limit), total)
        return ResultSlice(
            meta=meta,
            content=text[start:end],
            offset=start,
            truncated=end < total,
            next_offset=end if end < total else None,
        )

    def grep(
        self, result_id: str, owner_id: str, query: str, *, limit: int = 20
    ) -> list[dict]:
        """Line matches inside a result.

        Lets the model answer a targeted question about a large payload
        without ever loading the payload.
        """
        text = self._full_text(result_id, owner_id)
        needle = (query or "").strip().lower()
        if not needle:
            return []
        hits: list[dict] = []
        for number, line in enumerate(text.splitlines(), start=1):
            if needle in line.lower():
                hits.append({"line": number, "text": line[:500]})
                if len(hits) >= limit:
                    break
        return hits

    # ---- reference resolution --------------------------------------------

    def resolve(
        self,
        value: Any,
        owner_id: str,
        *,
        max_depth: int = 8,
        _seen: frozenset[str] = frozenset(),
        _depth: int = 0,
    ) -> Any:
        """Replace every ``{"$result": id}`` marker with the stored payload.

        Called by the executor just before a skill runs, which is the whole
        trick: the model passes a 40-character handle, the skill receives the
        real data, and the transcript only ever shows the handle.

        Resolution is transitive but deliberately shallow in shape: if a stored
        payload is *itself* a bare reference marker -- a skill that passes a
        handle on rather than the data -- the chain is followed. Nothing else
        inside a payload is re-scanned, because a skill that legitimately
        returns data containing a ``$result`` key must get that data back
        unchanged rather than have it silently dereferenced.
        """
        if _depth > max_depth:
            raise ResultTooDeep(f"result references nested deeper than {max_depth}")
        if isinstance(value, dict):
            if len(value) == 1 and RESULT_REF_KEY in value:
                result_id = value[RESULT_REF_KEY]
                if not isinstance(result_id, str):
                    raise ValueError(f"{RESULT_REF_KEY} must be a result_id string")
                if result_id in _seen:
                    raise ResultCycle(f"result {result_id} references itself")
                text = self._full_text(result_id, owner_id)
                if len(text.encode("utf-8")) > MAX_RESOLVE_BYTES:
                    raise ValueError(
                        f"result {result_id} is too large to inline "
                        f"(limit {MAX_RESOLVE_BYTES} bytes); read it in slices instead"
                    )
                content_type = self.meta(result_id, owner_id).content_type
                payload = _coerce(text, content_type)
                if _is_ref(payload):
                    # Unconditionally follow the chain: returning the raw marker
                    # here would hand a skill a literal {"$result": ...} as if it
                    # were data. The depth check at the top of this method is what
                    # stops a long or looping chain.
                    return self.resolve(
                        payload,
                        owner_id,
                        max_depth=max_depth,
                        _seen=_seen | {result_id},
                        _depth=_depth + 1,
                    )
                return payload
            return {
                key: self.resolve(
                    item,
                    owner_id,
                    max_depth=max_depth,
                    _seen=_seen,
                    _depth=_depth + 1,
                )
                for key, item in value.items()
            }
        if isinstance(value, list):
            return [
                self.resolve(
                    item,
                    owner_id,
                    max_depth=max_depth,
                    _seen=_seen,
                    _depth=_depth + 1,
                )
                for item in value
            ]
        if isinstance(value, tuple):
            return tuple(
                self.resolve(
                    item,
                    owner_id,
                    max_depth=max_depth,
                    _seen=_seen,
                    _depth=_depth + 1,
                )
                for item in value
            )
        return value

    def find_parent(self, arguments: Any) -> str | None:
        """First result id referenced by a tool call, for lineage tracking."""
        if isinstance(arguments, dict):
            if len(arguments) == 1 and RESULT_REF_KEY in arguments:
                return arguments[RESULT_REF_KEY]
            for item in arguments.values():
                found = self.find_parent(item)
                if found:
                    return found
        elif isinstance(arguments, (list, tuple)):
            for item in arguments:
                found = self.find_parent(item)
                if found:
                    return found
        return None

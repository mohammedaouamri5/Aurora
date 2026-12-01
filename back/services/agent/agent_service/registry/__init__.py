"""Skill registry: the authoritative catalogue of Aurora's capabilities.

Qdrant holds a *derived* search index over these rows (see
:mod:`agent_service.index`). The index can always be thrown away and rebuilt;
the rows cannot. Keeping the split explicit is what stops a model from
discovering a skill that no executor can resolve.
"""

from .store import (
    PROCESS_RUNTIME_TYPES,
    RUNTIME_GO_BINARY,
    RUNTIME_GO_RUN,
    RUNTIME_HTTP,
    RUNTIME_PYTHON,
    RUNTIME_PYTHON_FUNCTION,
    RUNTIME_TYPES,
    STATUS_ACTIVE,
    STATUS_DEPRECATED,
    Registry,
    SkillRecord,
)

__all__ = [
    "PROCESS_RUNTIME_TYPES",
    "RUNTIME_GO_BINARY",
    "RUNTIME_GO_RUN",
    "RUNTIME_HTTP",
    "RUNTIME_PYTHON",
    "RUNTIME_PYTHON_FUNCTION",
    "RUNTIME_TYPES",
    "STATUS_ACTIVE",
    "STATUS_DEPRECATED",
    "Registry",
    "SkillRecord",
]

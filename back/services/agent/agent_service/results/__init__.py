"""Result store: large skill output, addressed by short handles."""

from .store import (
    MAX_RESOLVE_BYTES,
    RESULT_REF_KEY,
    ResultCycle,
    ResultMeta,
    ResultNotFound,
    ResultSlice,
    ResultStore,
    ResultTooDeep,
)

__all__ = [
    "MAX_RESOLVE_BYTES",
    "RESULT_REF_KEY",
    "ResultCycle",
    "ResultMeta",
    "ResultNotFound",
    "ResultSlice",
    "ResultStore",
    "ResultTooDeep",
]

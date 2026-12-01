"""Lexical fallback for skill discovery.

If Qdrant or the embedding gateway is down, discovery should degrade rather
than fail: a rough token-overlap score over the registry's own text is far
better than telling the model it has no capabilities. It is intentionally
simple and is never used when the semantic index is healthy.
"""

from __future__ import annotations

import re

from .qdrant_index import SearchHit

_TOKEN = re.compile(r"[a-z0-9]+")
_STOPWORDS = {
    "a", "an", "and", "any", "are", "as", "at", "be", "by", "do", "does", "for",
    "from", "how", "i", "in", "is", "it", "me", "my", "of", "on", "or", "please",
    "that", "the", "this", "to", "was", "what", "when", "where", "which", "with",
    "you", "your",
}


def _tokens(text: str) -> set[str]:
    return {t for t in _TOKEN.findall((text or "").lower()) if t not in _STOPWORDS}


def _score(query_tokens: set[str], text: str) -> float:
    if not query_tokens:
        return 0.0
    text_tokens = _tokens(text)
    if not text_tokens:
        return 0.0
    overlap = query_tokens & text_tokens
    if not overlap:
        return 0.0
    # Length-normalised so a long description does not beat a tight phrase.
    return len(overlap) / (len(overlap) + 0.5 * (len(text_tokens) - len(overlap)))


def _corroborated(query_tokens: set[str], text: str) -> bool:
    """Is there a real signal here, or one incidental shared word?

    The semantic index has a relevance floor, but this fallback cannot use a
    numeric one: measured over the same queries, genuine requests score
    0.44-1.00 and out-of-domain requests 0.00-0.40, so any threshold tight
    enough to reject the false positives also starts rejecting real ones.

    The signal available without a threshold is *agreement*. One shared word is
    a coincidence -- "play some music" reaches web-search purely through the
    "some" in "find me some recent news". Two independent words is a pattern.
    A single-word query is exempt, because it has no second word to corroborate
    with and demanding one would make "email" unable to find the email skill.
    """
    if len(query_tokens) < 2:
        return True
    return len(query_tokens & _tokens(text)) >= 2


def _best_for(record, query_tokens: set[str]) -> tuple[float, str, bool]:
    """Score one record against one query.

    Corroboration is judged per query, never across the union of several. A
    ``fetch_tools`` call is a list of *independent* capabilities -- "age of the
    US president" and "2" are two separate questions -- so requiring agreement
    between words drawn from different questions would demand a connection
    that the caller never meant.
    """
    candidates = [record.capability_text(), *record.examples]
    best = 0.0
    best_text = candidates[0] if candidates else ""
    corroborated = False
    for text in candidates:
        value = _score(query_tokens, text)
        if value > best:
            best, best_text = value, text
        if value > 0 and _corroborated(query_tokens, text):
            corroborated = True
    return best, best_text, corroborated


def lexical_search(records, queries, limit: int = 5) -> list[SearchHit]:
    """Best-effort ranking of skills against one or more queries."""
    token_sets = [tokens for tokens in (_tokens(q) for q in queries or []) if tokens]
    if not token_sets:
        return []

    best: dict[str, SearchHit] = {}
    for record in records:
        for query_tokens in token_sets:
            score, text, corroborated = _best_for(record, query_tokens)
            if score <= 0 or not corroborated:
                continue
            current = best.get(record.skill_id)
            if current is None or score > current.score:
                best[record.skill_id] = SearchHit(
                    skill_id=record.skill_id,
                    score=score,
                    matched=text,
                    kind="lexical",
                )
    return sorted(best.values(), key=lambda h: h.score, reverse=True)[:limit]

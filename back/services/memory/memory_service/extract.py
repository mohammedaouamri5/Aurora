"""Memory extraction: decide what a user message is worth remembering.

Extraction is deliberately conservative and only ever uses user-authored
content -- assistant output is never treated as a fact about the user
(goal §13). The LLM decision goes through the LLM gateway.
"""

from __future__ import annotations

import json
import logging

logger = logging.getLogger("aurora-memory")

EXTRACTION_PROMPT = (
    "You extract durable facts about the USER from their messages. "
    "Return ONLY a JSON array of short, standalone statements written in the "
    "third person (e.g. \"The user lives in Cairo\"). "
    "Include stable preferences, personal details, ongoing projects and goals. "
    "Never include assistant statements, questions, small talk, or transient "
    "context. If there is nothing worth remembering, return []."
)


def parse_facts(raw: str) -> list[str]:
    """Best-effort parse of an LLM reply into a list of fact strings."""
    if not raw:
        return []
    text = raw.strip()
    if text.startswith("```"):
        text = text.strip("`")
        if "\n" in text:
            text = text.split("\n", 1)[1]
    start, end = text.find("["), text.rfind("]")
    if start == -1 or end == -1 or end < start:
        return []
    try:
        data = json.loads(text[start : end + 1])
    except (ValueError, TypeError):
        logger.warning("could not parse extraction output: %r", raw[:200])
        return []
    if not isinstance(data, list):
        return []
    facts = []
    for item in data:
        if isinstance(item, str) and item.strip():
            facts.append(item.strip())
    return facts


class Extractor:
    """Turns user text into candidate memory facts using the LLM gateway."""

    def __init__(self, llm):
        self.llm = llm

    def extract(self, texts: list[str]) -> list[str]:
        joined = "\n".join(t.strip() for t in texts if t and t.strip())
        if not joined:
            return []
        try:
            raw = self.llm.chat(
                [("system", EXTRACTION_PROMPT), ("user", joined)]
            )
        except Exception as err:  # noqa: BLE001 - extraction must never break chat
            logger.warning("memory extraction failed: %s", err)
            return []
        return parse_facts(raw)

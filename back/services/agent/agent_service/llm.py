"""The chat model, and the guard on which one a run is allowed to use.

A run may name a model, but only one from :data:`settings.available_models`. The
allowlist is operator-curated because every selectable model has to support
Ollama's ``tools`` capability: the runtime binds three StructuredTools on every
turn, so a model that cannot emit tool calls does not fail loudly, it just
answers in prose with nothing discovered.

``resolve_model`` never talks to Ollama. It is a pure check against config, so a
bad name becomes a 400 at the HTTP layer rather than an opaque failure from
inside the chat client.
"""

from langchain_core.language_models.chat_models import BaseChatModel
from langchain_ollama import ChatOllama

from .config import settings


class ModelSelectionError(ValueError):
    """A caller asked for a model that is not in the allowlist.

    Carries the offending name structurally and lists the ids that would work,
    so the HTTP layer can report it without re-parsing the prose.
    """

    def __init__(self, unknown: str, available: tuple[str, ...] | list[str] = ()):
        self.unknown = unknown
        self.available = list(available)
        super().__init__(self._render())

    def _render(self) -> str:
        message = f"unknown model: {self.unknown}"
        if self.available:
            message += f". Choose one of: {', '.join(self.available)}"
        else:
            message += ". No models are configured for this agent."
        return message


def resolve_model(name: str | None) -> str:
    """Turn a requested model into the one to run, or refuse.

    ``None`` means "whatever the deployment defaults to", which is in the
    allowlist by construction.
    """
    if not name:
        return settings.ollama_model
    if name not in settings.available_models:
        raise ModelSelectionError(name, settings.available_models)
    return name


def build_chat_model(model: str | None = None) -> BaseChatModel:
    return ChatOllama(
        base_url=settings.ollama_base_url,
        model=model or settings.ollama_model,
        temperature=0.2,
    )
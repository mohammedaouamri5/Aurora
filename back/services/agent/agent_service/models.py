from pydantic import BaseModel, Field


class SkillInfo(BaseModel):
    # The registry key, and what a caller must send back to pin this skill. Kept
    # alongside name because name is a display label that need not match it: a
    # skill registered as id "web-search" with name "Web search" cannot be
    # selected by its name alone.
    skill_id: str
    name: str
    description: str
    tags: list[str] = Field(default_factory=list)


class SkillsResponse(BaseModel):
    skills: list[SkillInfo]


# ---- registry -------------------------------------------------------------


class RegisterSkillRequest(BaseModel):
    """Create or update a skill in the registry of record."""

    skill_id: str = Field(..., min_length=1, max_length=128)
    name: str = Field("", max_length=255)
    description: str = Field(..., min_length=1)
    purpose: str | None = None
    # A skill is either an HTTP endpoint or a program the sandbox runs. The two
    # families are chosen here; process runtimes additionally need an entrypoint
    # and must declare a permissions block.
    runtime_type: str = Field(
        "http",
        description="http | go_binary | go_run | python | python_function",
    )
    executor_url: str | None = Field(
        None, description="absolute URL the agent POSTs the arguments to (http only)"
    )
    entrypoint: str | None = Field(
        None,
        description=(
            "program to run, relative to the skill's directory (process runtimes). "
            "'file.py:function' for python_function"
        ),
    )
    timeout_seconds: int | None = Field(
        None, ge=1, le=300, description="per-run wall clock; None uses the default"
    )
    # A declaration of what the skill needs, never a grant. The effective
    # permissions are decided per user by the permission manager.
    permissions: dict | None = Field(
        None,
        description=(
            "{\"required\": [...], \"optional\": [...]}; mandatory for process "
            "runtimes. Each entry names a permission and, for filesystem access, "
            "a scope of absolute paths."
        ),
    )
    input_schema: dict = Field(default_factory=dict)
    output_schema: dict | None = None
    tags: list[str] = Field(default_factory=list)
    # Phrasings that should retrieve this skill. Without at least one the skill
    # is reachable only by its canonical metadata text.
    examples: list[str] = Field(default_factory=list)
    visible: bool = True

    model_config = {"extra": "ignore"}


class SkillDetail(BaseModel):
    skill_id: str
    name: str
    description: str
    purpose: str | None = None
    runtime_type: str
    executor_url: str | None = None
    entrypoint: str | None = None
    timeout_seconds: int | None = None
    permissions: dict = Field(default_factory=dict)
    input_schema: dict = Field(default_factory=dict)
    output_schema: dict | None = None
    tags: list[str] = Field(default_factory=list)
    status: str
    version: int
    visible: bool
    examples: list[str] = Field(default_factory=list)


class ReindexResponse(BaseModel):
    points: int


# ---- the semantic index, as browsed ----------------------------------------


class IndexedSkill(BaseModel):
    """One skill as the retrieval layer sees it.

    ``examples`` is the part worth reading. Retrieval matches a user's wording
    against these phrasings, so a skill with two vague ones is a skill the model
    will struggle to find no matter how good its description reads.
    """

    skill_id: str
    name: str
    description: str
    tags: list[str] = Field(default_factory=list)
    capability_text: str = ""
    examples: list[str] = Field(default_factory=list)
    point_count: int = 0


class IndexBrowseResponse(BaseModel):
    available: bool
    collection: str | None = None
    min_score: float | None = None
    point_count: int = 0
    skills: list[IndexedSkill] = Field(default_factory=list)


class HealthResponse(BaseModel):
    status: str
    skills: int
    index_points: int
    index_enabled: bool
    sandbox: dict | None = None


# ---- permissions -----------------------------------------------------------


class PermissionView(BaseModel):
    """One declared permission and this user's decision about it."""

    permission: str
    required: bool
    scope: dict = Field(default_factory=dict)
    supported: bool
    #: ask | granted | denied | stale | unavailable
    status: str
    decision: str | None = None
    duration: str | None = None
    used: bool = False


class SkillPermissionsResponse(BaseModel):
    skill_id: str
    permissions: list[PermissionView] = Field(default_factory=list)


class DecidePermissionRequest(BaseModel):
    permission: str
    decision: str = Field(..., description="granted | denied")
    duration: str = Field(..., description="once | session | persistent")
    scope: dict | None = Field(
        None, description="optional narrowing; must cover the declared paths"
    )

    model_config = {"extra": "ignore"}


class DecidePermissionResponse(BaseModel):
    skill_id: str
    permission: str
    decision: str
    duration: str
    scope: dict = Field(default_factory=dict)


class AgentRequest(BaseModel):
    messages: list[dict[str, str]] = Field(
        ..., description="chat history: [{role: system|user|ai, content}]"
    )
    model: str | None = Field(
        None,
        description=(
            "chat model for this run; must be one of the ids from GET /models. "
            "None uses the configured default"
        ),
    )


class AgentResponse(BaseModel):
    content: str
    skills_used: list[str]


class CreateWorkflowRequest(BaseModel):
    title: str | None = Field(None, description="workflow title; defaults to the first prompt")

    model_config = {"extra": "ignore"}


class WorkflowOut(BaseModel):
    workflowId: str
    title: str
    createdAt: str | None = None


class WorkflowsResponse(BaseModel):
    workflows: list[WorkflowOut]


class TurnOut(BaseModel):
    id: str
    role: str
    content: str
    skills: list[str] = Field(default_factory=list)
    createdAt: str | None = None


class TurnsResponse(BaseModel):
    turns: list[TurnOut]


class StreamRequest(BaseModel):
    workflowId: str | None = Field(None, description="existing workflow; None creates one")
    text: str = Field(..., min_length=1, description="user message that starts the run")
    model: str | None = Field(
        None,
        description=(
            "chat model for this run; must be one of the ids from GET /models. "
            "None uses the configured default"
        ),
    )


# ---- the trace: a run, taken apart ----------------------------------------


class TraceEventOut(BaseModel):
    """One step of a run.

    ``detail`` is whatever that step knows about itself: the arguments a tool
    was called with, the id and size of a stored result, a model call's token
    usage. It is a free-form dict on purpose -- the kinds of step differ, and a
    union of shapes would mean the client has to guess which fields exist.
    """

    id: str
    seq: int
    turnId: str | None = None
    kind: str
    name: str = ""
    status: str = "ok"
    durationMs: int | None = None
    detail: dict | None = None
    createdAt: str | None = None


class TraceSummary(BaseModel):
    """The totals, so a caller does not have to fold the events itself.

    ``missingRuns`` counts prompts that have no trace at all, which is how a
    client tells "this workflow never ran" apart from "this workflow ran before
    tracing existed" instead of showing an empty page for both.
    """

    runs: int = 0
    llmCalls: int = 0
    toolCalls: int = 0
    errors: int = 0
    skills: list[str] = Field(default_factory=list)
    results: int = 0
    bytesStored: int = 0
    totalDurationMs: int = 0
    models: list[str] = Field(default_factory=list)
    missingRuns: int = 0


class TraceResponse(BaseModel):
    workflowId: str
    title: str
    events: list[TraceEventOut] = Field(default_factory=list)
    summary: TraceSummary = Field(default_factory=TraceSummary)


class ResultPeekResponse(BaseModel):
    """A stored result as it is right now.

    ``available`` false means the body has expired out of the store. Results are
    temporary by design -- a trace outlives its payloads, which is exactly why
    the trace records the size and lineage rather than relying on being able to
    read the body back later.
    """

    resultId: str
    available: bool
    skillId: str | None = None
    contentType: str | None = None
    size: int | None = None
    storage: str | None = None
    parentId: str | None = None
    inputSummary: str | None = None
    content: str | None = None
    truncated: bool = False


class ModelsResponse(BaseModel):
    """What the model picker may offer, and which one a run gets by default."""

    models: list[str]
    default: str
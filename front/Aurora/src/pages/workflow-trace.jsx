import { useEffect, useMemo, useState } from "react"
import { useDispatch, useSelector } from "react-redux"
import { useNavigate, useParams } from "react-router-dom"
import {
  Box,
  Button,
  Chip,
  CircularProgress,
  IconButton,
  Typography,
} from "@mui/material"
import {
  ArrowBack as ArrowBackIcon,
  Bolt as BoltIcon,
  CheckCircle as CheckCircleIcon,
  ErrorOutline as ErrorIcon,
  ExpandMore as ExpandMoreIcon,
  FolderOpen as FolderOpenIcon,
  HelpOutline as UnknownIcon,
  Inventory2 as InventoryIcon,
  Psychology as PsychologyIcon,
  Refresh as RefreshIcon,
  Search as SearchIcon,
  Schedule as ScheduleIcon,
  Storage as StorageIcon,
  Terminal as TerminalIcon,
} from "@mui/icons-material"
import { useTheme } from "../hooks/use-theme"
import { DynamicGlassPanel } from "../components/aurora/dynamic-glass-panel.jsx"
import { GetWorkflowResult, GetWorkflowTrace } from "../redux/workflowsSlice"

// One place that knows how a step of a run is drawn. The kinds are the backend's
// vocabulary, so a step added there without an entry here shows up as an
// unlabelled row rather than as nothing at all.
const KIND_META = {
  run_start: { label: "Run started", icon: ScheduleIcon, color: (t) => t.AURORA_PRIMARY },
  llm_call: { label: "Model call", icon: PsychologyIcon, color: (t) => t.AURORA_SECONDARY },
  tool_call: { label: "Tool call", icon: TerminalIcon, color: (t) => t.AURORA_ACCENT },
  discover: { label: "Discovery", icon: SearchIcon, color: (t) => t.AURORA_ACCENT },
  invoke: { label: "Skill ran", icon: BoltIcon, color: (t) => t.AURORA_PRIMARY },
  run_end: { label: "Run finished", icon: CheckCircleIcon, color: (t) => t.AURORA_PRIMARY },
  error: { label: "Run failed", icon: ErrorIcon, color: (t) => t.RECORDING_RED },
}

const FILTERS = [
  { key: "all", label: "Everything", kinds: null },
  { key: "model", label: "Model calls", kinds: ["llm_call"] },
  { key: "tools", label: "Tool calls", kinds: ["tool_call", "discover"] },
  { key: "results", label: "Results stored", kinds: ["invoke"] },
  { key: "errors", label: "Errors", kinds: ["error"] },
]

function formatBytes(bytes) {
  const n = Number(bytes) || 0
  if (n < 1024) return `${n} B`
  if (n < 1024 * 1024) return `${(n / 1024).toFixed(1)} KB`
  return `${(n / (1024 * 1024)).toFixed(2)} MB`
}

function formatDuration(ms) {
  if (ms === null || ms === undefined) return null
  if (ms < 1000) return `${ms} ms`
  return `${(ms / 1000).toFixed(ms < 10000 ? 2 : 1)} s`
}

function formatTime(value) {
  if (!value) return ""
  const date = new Date(value)
  if (Number.isNaN(date.getTime())) return ""
  return date.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" })
}

// Where a result body ended up. Spelled out rather than shown as the raw tier,
// because "memory" is not obviously the same thing as "gone when the process
// restarts".
const STORAGE_LABEL = {
  inline: "Redis, inline with the index",
  blob: "S3 (Garage), past the inline limit",
  memory: "In-process fallback (Redis unreachable)",
}

function StatTile({ label, value, hint, color }) {
  const { theme } = useTheme()
  return (
    <Box
      sx={{
        flex: "1 1 120px",
        minWidth: 120,
        p: 1.4,
        borderRadius: 2,
        bgcolor: theme.SIDEBAR_HOVER,
        border: `1px solid ${theme.BORDER_COLOR}`,
      }}
    >
      <Typography
        sx={{
          fontSize: "10.5px",
          letterSpacing: "0.07em",
          textTransform: "uppercase",
          color: theme.TEXT_SECONDARY_CHAT,
          fontWeight: 600,
        }}
      >
        {label}
      </Typography>
      <Typography sx={{ fontSize: "19px", fontWeight: 700, color: color || theme.TEXT_PRIMARY, mt: 0.3 }}>
        {value}
      </Typography>
      {hint && (
        <Typography sx={{ fontSize: "11px", color: theme.TEXT_SECONDARY, mt: 0.2 }}>
          {hint}
        </Typography>
      )}
    </Box>
  )
}

function DetailBlock({ label, children }) {
  const { theme } = useTheme()
  return (
    <Box sx={{ mt: 1, display: "flex", flexDirection: "column", gap: 0.6 }}>
      {label && (
        <Typography
          sx={{
            fontSize: "10.5px",
            letterSpacing: "0.07em",
            textTransform: "uppercase",
            color: theme.TEXT_SECONDARY_CHAT,
            fontWeight: 600,
          }}
        >
          {label}
        </Typography>
      )}
      {children}
    </Box>
  )
}

function Pre({ children }) {
  const { theme } = useTheme()
  return (
    <Box
      component="pre"
      sx={{
        m: 0,
        p: 1.1,
        borderRadius: 1.5,
        bgcolor: theme.SIDEBAR_BG,
        border: `1px solid ${theme.BORDER_COLOR}`,
        color: theme.TEXT_SECONDARY,
        fontSize: "11.5px",
        fontFamily: "monospace",
        whiteSpace: "pre-wrap",
        wordBreak: "break-word",
        maxHeight: 340,
        overflow: "auto",
      }}
    >
      {children}
    </Box>
  )
}

function ResultViewer({ workflowId, resultId, onClose }) {
  const { theme } = useTheme()
  const dispatch = useDispatch()
  const { results, resultsStatus } = useSelector((s) => s.workflows)
  const result = results[resultId]
  const status = resultsStatus[resultId] || "idle"

  useEffect(() => {
    // Fetched on open rather than with the trace: a trace can hold dozens of
    // results and reading one is rare, so loading them all would be the page
    // doing work nobody asked for.
    if (status === "idle" && resultId) {
      dispatch(GetWorkflowResult({ workflowId, resultId }))
    }
  }, [dispatch, status, resultId, workflowId])

  return (
    <Box sx={{ mt: 1 }}>
      <Box sx={{ display: "flex", alignItems: "center", gap: 1, mb: 0.6 }}>
        <StorageIcon sx={{ fontSize: 13, color: theme.AURORA_ACCENT }} />
        <Typography sx={{ fontSize: "11.5px", fontWeight: 600, color: theme.TEXT_PRIMARY }}>
          Stored result {resultId}
        </Typography>
        <Button
          size="small"
          onClick={onClose}
          sx={{ color: theme.TEXT_SECONDARY, textTransform: "none", fontSize: "11px", minWidth: 0, px: 0.8 }}
        >
          Close
        </Button>
      </Box>

      {status === "loading" && (
        <Box sx={{ display: "flex", gap: 0.8, alignItems: "center" }}>
          <CircularProgress size={12} sx={{ color: theme.AURORA_PRIMARY }} />
          <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY_CHAT }}>Reading…</Typography>
        </Box>
      )}

      {status === "failed" && (
        <Typography sx={{ fontSize: "12px", color: theme.RECORDING_RED }}>
          This result could not be read. The store did not answer, and the trace row above is
          all that is left of it.
        </Typography>
      )}

      {status === "ready" && result?.available === false && (
        <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY_CHAT }}>
          This result has expired out of the store. Results are temporary by design — the
          trace keeps what happened, not the payload.
        </Typography>
      )}

      {status === "ready" && result?.available && (
        <>
          <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.6, mb: 0.8 }}>
            <Chip size="small" label={result.skillId} sx={{ fontSize: "11px", height: 20 }} />
            <Chip size="small" label={result.contentType} sx={{ fontSize: "11px", height: 20 }} />
            <Chip size="small" label={formatBytes(result.size)} sx={{ fontSize: "11px", height: 20 }} />
            <Chip
              size="small"
              label={STORAGE_LABEL[result.storage] || result.storage || "unknown tier"}
              sx={{ fontSize: "11px", height: 20 }}
            />
            {result.inputSummary && (
              <Chip size="small" label={`args: ${result.inputSummary}`} sx={{ fontSize: "11px", height: 20 }} />
            )}
          </Box>
          <Pre>{result.content}</Pre>
          {result.truncated && (
            <Typography sx={{ fontSize: "11px", color: theme.TEXT_SECONDARY, mt: 0.5 }}>
              Truncated: only the first part of this payload is shown.
            </Typography>
          )}
        </>
      )}
    </Box>
  )
}

function EventRow({ event, workflowId, expanded, onToggle, resultId, onOpenResult, onCloseResult }) {
  const { theme } = useTheme()
  const meta = KIND_META[event.kind] || {
    label: event.kind,
    icon: UnknownIcon,
    color: () => theme.TEXT_SECONDARY,
  }
  const Icon = meta.icon
  const color = meta.color(theme)
  const failed = event.status === "error"
  const detail = event.detail || {}
  const elapsed = formatDuration(event.durationMs)

  // The fields worth promoting to their own line. Everything else is shown as
  // the raw record, so nothing the backend recorded is hidden by this list.
  const promoted = []
  if (detail.prompt) promoted.push(["Prompt", detail.prompt])
  if (detail.queries?.length) promoted.push(["Asked for", detail.queries.join(" · ")])
  if (detail.skillIds?.length) promoted.push(["Matched", detail.skillIds.join(", ")])
  if (detail.error) promoted.push(["Error", detail.error])
  if (detail.skillsUsed?.length) promoted.push(["Skills that ran", detail.skillsUsed.join(", ")])

  return (
    <Box
      sx={{
        display: "flex",
        gap: 1.2,
        p: 1.2,
        borderRadius: 2,
        bgcolor: failed ? `${theme.RECORDING_RED}0d` : "transparent",
        border: `1px solid ${failed ? `${theme.RECORDING_RED}35` : "transparent"}`,
        "&:hover": { bgcolor: failed ? `${theme.RECORDING_RED}14` : theme.SIDEBAR_HOVER },
      }}
    >
      <Box
        sx={{
          width: 26,
          height: 26,
          flexShrink: 0,
          borderRadius: 1.5,
          display: "flex",
          alignItems: "center",
          justifyContent: "center",
          bgcolor: `${color}18`,
          border: `1px solid ${color}45`,
        }}
      >
        <Icon sx={{ fontSize: 14, color }} />
      </Box>

      <Box sx={{ flex: 1, minWidth: 0 }}>
        <Box
          onClick={onToggle}
          sx={{ display: "flex", alignItems: "center", gap: 1, cursor: "pointer", flexWrap: "wrap" }}
        >
          <Typography sx={{ fontSize: "10.5px", letterSpacing: "0.07em", textTransform: "uppercase", color, fontWeight: 700 }}>
            {meta.label}
          </Typography>
          {event.name && (
            <Typography sx={{ fontSize: "13px", color: theme.TEXT_PRIMARY, fontFamily: "monospace" }}>
              {event.name}
            </Typography>
          )}
          {failed && (
            <Chip
              size="small"
              label="error"
              sx={{ height: 17, fontSize: "10px", fontWeight: 700, bgcolor: `${theme.RECORDING_RED}22`, color: theme.RECORDING_RED }}
            />
          )}
          {elapsed && (
            <Typography sx={{ fontSize: "11px", color: theme.TEXT_SECONDARY }}>{elapsed}</Typography>
          )}
          <Typography sx={{ fontSize: "11px", color: theme.TEXT_SECONDARY_CHAT, ml: "auto" }}>
            {formatTime(event.createdAt)}
          </Typography>
          <ExpandMoreIcon
            sx={{
              fontSize: 16,
              color: theme.TEXT_SECONDARY,
              transform: expanded ? "rotate(180deg)" : "none",
              transition: "transform 0.15s ease",
            }}
          />
        </Box>

        {/* Always visible, because the result store is the step people look for
            and it should never be behind a click. */}
        {event.kind === "invoke" && (
          <Box sx={{ display: "flex", alignItems: "center", gap: 1, mt: 0.6, flexWrap: "wrap" }}>
            <Chip
              size="small"
              icon={<Inventory2Icon sx={{ fontSize: "12px !important" }} />}
              label={`result ${detail.resultId || "?"} · ${formatBytes(detail.sizeBytes)}`}
              sx={{ fontSize: "11px", height: 21, color: theme.TEXT_SECONDARY, border: `1px solid ${theme.BORDER_COLOR}` }}
            />
            <Chip
              size="small"
              label={STORAGE_LABEL[detail.storage] || detail.storage || "unknown tier"}
              sx={{ fontSize: "11px", height: 21, color: theme.TEXT_SECONDARY, border: `1px solid ${theme.BORDER_COLOR}` }}
            />
            {detail.parentId && (
              <Chip
                size="small"
                icon={<FolderOpenIcon sx={{ fontSize: "12px !important" }} />}
                // The lineage is the whole point of the handle: this result was
                // handed a previous one instead of the model pasting the data.
                label={`fed from ${detail.parentId}`}
                sx={{ fontSize: "11px", height: 21, color: theme.AURORA_SECONDARY, border: `1px solid ${theme.AURORA_SECONDARY}45` }}
              />
            )}
          </Box>
        )}

        {expanded && (
          <Box onClick={(e) => e.stopPropagation()}>
            {promoted.map(([label, value]) => (
              <DetailBlock key={label} label={label}>
                <Typography sx={{ fontSize: "12px", color: theme.TEXT_PRIMARY, whiteSpace: "pre-wrap", wordBreak: "break-word" }}>
                  {String(value)}
                </Typography>
              </DetailBlock>
            ))}
            <DetailBlock label="Full record">
              <Pre>{JSON.stringify(detail, null, 2)}</Pre>
            </DetailBlock>
            {event.kind === "invoke" && detail.resultId && (
              <Button
                size="small"
                onClick={() => (resultId === detail.resultId ? onCloseResult() : onOpenResult(detail.resultId))}
                startIcon={<StorageIcon sx={{ fontSize: "14px !important" }} />}
                sx={{ color: theme.AURORA_PRIMARY, textTransform: "none", fontSize: "11.5px", mt: 1 }}
              >
                {resultId === detail.resultId ? "Hide stored result" : "View stored result"}
              </Button>
            )}
            {resultId === detail.resultId && (
              <ResultViewer workflowId={workflowId} resultId={detail.resultId} onClose={onCloseResult} />
            )}
          </Box>
        )}
      </Box>
    </Box>
  )
}

function RunBlock({ run, events, workflowId, expandedIds, onToggle, onOpenResult, onCloseResult, openResultId }) {
  const { theme } = useTheme()
  const [open, setOpen] = useState(run.index === 0)
  const start = run.events[0]
  const prompt = start?.detail?.prompt
  const end = run.events[run.events.length - 1]
  const failed = end?.status === "error" || run.events.some((e) => e.status === "error")
  const total = run.events.reduce((sum, e) => sum + (e.durationMs || 0), 0)

  return (
    <DynamicGlassPanel
      sx={{ p: 1.6, borderRadius: 2.5, display: "flex", flexDirection: "column", gap: 1 }}
    >
      <Box
        onClick={() => setOpen((v) => !v)}
        sx={{ display: "flex", alignItems: "center", gap: 1, cursor: "pointer", flexWrap: "wrap" }}
      >
        <Typography sx={{ fontSize: "12px", fontWeight: 700, color: failed ? theme.RECORDING_RED : theme.AURORA_PRIMARY }}>
          Run {run.index + 1}
        </Typography>
        <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY_CHAT, minWidth: 0, flex: 1, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
          {prompt || "(no prompt recorded)"}
        </Typography>
        {start?.name && (
          <Typography sx={{ fontSize: "11px", color: theme.TEXT_SECONDARY, fontFamily: "monospace" }}>
            {start.name}
          </Typography>
        )}
        <Typography sx={{ fontSize: "11px", color: theme.TEXT_SECONDARY }}>
          {run.events.length} steps · {formatDuration(total)}
        </Typography>
        {failed && (
          <Chip
            size="small"
            label="failed"
            sx={{ height: 18, fontSize: "10px", fontWeight: 700, bgcolor: `${theme.RECORDING_RED}22`, color: theme.RECORDING_RED }}
          />
        )}
        <ExpandMoreIcon
          sx={{
            fontSize: 17,
            color: theme.TEXT_SECONDARY,
            transform: open ? "rotate(180deg)" : "none",
            transition: "transform 0.15s ease",
          }}
        />
      </Box>

      {open && (
        <Box sx={{ display: "flex", flexDirection: "column", gap: 0.3 }}>
          {run.events.map((event) => (
            <EventRow
              key={event.id}
              event={event}
              workflowId={workflowId}
              expanded={expandedIds[event.id] === true}
              onToggle={() => onToggle(event.id)}
              resultId={openResultId}
              onOpenResult={onOpenResult}
              onCloseResult={onCloseResult}
            />
          ))}
        </Box>
      )}
    </DynamicGlassPanel>
  )
}

export default function WorkflowTrace() {
  const { theme } = useTheme()
  const navigate = useNavigate()
  const dispatch = useDispatch()
  const { workflowId } = useParams()
  const { list, trace, traceStatus } = useSelector((s) => s.workflows)
  const [filter, setFilter] = useState("all")
  const [expandedIds, setExpandedIds] = useState({})
  const [openResultId, setOpenResultId] = useState(null)
  const [refreshing, setRefreshing] = useState(false)

  useEffect(() => {
    if (workflowId) dispatch(GetWorkflowTrace({ workflowId }))
  }, [dispatch, workflowId])

  useEffect(() => {
    // Refuse to read a result for a workflow that is not the one on screen.
    setOpenResultId(null)
    setExpandedIds({})
  }, [workflowId])

  const record = workflowId ? trace[workflowId] : null
  const status = workflowId ? traceStatus[workflowId] : "idle"
  const workflow = list.find((wf) => wf.workflowId === workflowId)

  const runs = useMemo(() => {
    const events = record?.events || []
    const keep = FILTERS.find((f) => f.key === filter)?.kinds
    // Grouped by the user turn that caused them: a trace of several prompts is
    // several runs, and one flat list would interleave them into noise.
    const byTurn = new Map()
    for (const event of events) {
      if (keep && !keep.includes(event.kind)) continue
      const key = event.turnId || "none"
      if (!byTurn.has(key)) byTurn.set(key, [])
      byTurn.get(key).push(event)
    }
    return [...byTurn.entries()].map(([turnId, runEvents], index) => ({
      index,
      turnId,
      events: runEvents,
    }))
  }, [record, filter])

  const summary = record?.summary || {}
  const loading = status === "loading" || (status === "idle" && !record)
  const errored = status === "failed"

  const handleRefresh = async () => {
    setRefreshing(true)
    // Forced: the point of the button is a run that has just finished, which the
    // cached trace cannot know about.
    await dispatch(GetWorkflowTrace({ workflowId, force: true }))
    setRefreshing(false)
  }

  const toggle = (id) => setExpandedIds((prev) => ({ ...prev, [id]: !prev[id] }))

  return (
    <Box
      sx={{
        width: "86%",
        maxWidth: 1180,
        margin: "0 auto",
        marginTop: "5vh",
        pb: 5,
        display: "flex",
        flexDirection: "column",
        gap: 2,
      }}
    >
      <Box sx={{ display: "flex", alignItems: "flex-start", gap: 1.5, flexWrap: "wrap" }}>
        <IconButton onClick={() => navigate("/agent")} sx={{ color: theme.TEXT_SECONDARY, mt: 0.3 }}>
          <ArrowBackIcon />
        </IconButton>
        <Box sx={{ flex: 1, minWidth: 240 }}>
          <Typography
            sx={{
              color: theme.TEXT_PRIMARY,
              fontWeight: 700,
              fontSize: "17px",
              textShadow: `0 0 15px ${theme.AURORA_PRIMARY}50`,
            }}
          >
            {record?.title || workflow?.title || "Workflow breakdown"}
          </Typography>
          <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY, mt: 0.3 }}>
            Every model call, tool call and stored result of this workflow, in the order it
            happened.
          </Typography>
        </Box>
        <Button
          variant="outlined"
          startIcon={refreshing ? <CircularProgress size={13} /> : <RefreshIcon />}
          onClick={handleRefresh}
          disabled={refreshing || !workflowId}
          sx={{ borderColor: theme.BORDER_COLOR, color: theme.TEXT_SECONDARY, textTransform: "none" }}
        >
          Refresh
        </Button>
      </Box>

      {loading && (
        <Box sx={{ display: "flex", justifyContent: "center", py: 6, gap: 1 }}>
          <CircularProgress size={20} sx={{ color: theme.AURORA_PRIMARY }} />
        </Box>
      )}

      {errored && (
        <DynamicGlassPanel sx={{ p: 2, borderRadius: 2 }}>
          <Typography sx={{ color: theme.RECORDING_RED, fontSize: "13px" }}>
            This workflow could not be read. It may have been deleted.
          </Typography>
          <Button size="small" onClick={() => navigate("/agent")} sx={{ color: theme.TEXT_SECONDARY, textTransform: "none", mt: 1 }}>
            Back to the studio
          </Button>
        </DynamicGlassPanel>
      )}

      {record && !loading && !errored && (
        <>
          <Box sx={{ display: "flex", gap: 1, flexWrap: "wrap" }}>
            <StatTile label="Runs" value={summary.runs ?? 0} />
            <StatTile label="Model calls" value={summary.llmCalls ?? 0} hint={summary.models?.join(", ")} color={theme.AURORA_SECONDARY} />
            <StatTile label="Tool calls" value={summary.toolCalls ?? 0} color={theme.AURORA_ACCENT} />
            <StatTile label="Results stored" value={summary.results ?? 0} hint={formatBytes(summary.bytesStored || 0)} />
            <StatTile label="Steps recorded" value={record.events.length} hint={`${formatDuration(summary.totalDurationMs)} in total`} />
            <StatTile
              label="Errors"
              value={summary.errors ?? 0}
              color={summary.errors ? theme.RECORDING_RED : theme.TEXT_PRIMARY}
            />
          </Box>

          {(summary.skills?.length > 0 || summary.missingRuns > 0) && (
            <Box sx={{ display: "flex", gap: 0.6, flexWrap: "wrap", alignItems: "center" }}>
              {summary.skills?.map((skill) => (
                <Chip
                  key={skill}
                  size="small"
                  icon={<BoltIcon sx={{ fontSize: "12px !important" }} />}
                  label={skill}
                  sx={{ fontSize: "11px", color: theme.AURORA_PRIMARY, border: `1px solid ${theme.AURORA_PRIMARY}45` }}
                />
              ))}
              {summary.missingRuns > 0 && (
                <Typography sx={{ fontSize: "11.5px", color: theme.TEXT_SECONDARY_CHAT }}>
                  {summary.missingRuns} prompt{summary.missingRuns > 1 ? "s" : ""} in this workflow
                  never ran, so {summary.missingRuns > 1 ? "they have" : "it has"} no trace.
                </Typography>
              )}
            </Box>
          )}

          <Box sx={{ display: "flex", gap: 0.8, flexWrap: "wrap" }}>
            {FILTERS.map((f) => (
              <Button
                key={f.key}
                size="small"
                onClick={() => setFilter(f.key)}
                sx={{
                  textTransform: "none",
                  fontSize: "11.5px",
                  color: filter === f.key ? theme.AURORA_PRIMARY : theme.TEXT_SECONDARY,
                  border: `1px solid ${filter === f.key ? `${theme.AURORA_PRIMARY}55` : theme.BORDER_COLOR}`,
                  borderRadius: 10,
                  minWidth: 0,
                  px: 1.2,
                }}
              >
                {f.label}
              </Button>
            ))}
          </Box>

          {record.events.length === 0 && (
            <DynamicGlassPanel sx={{ p: 3, borderRadius: 2.5 }}>
              <Typography sx={{ fontSize: "13px", color: theme.TEXT_PRIMARY, fontWeight: 600 }}>
                Nothing recorded yet
              </Typography>
              <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY_CHAT, mt: 0.5 }}>
                This workflow has no run to take apart. Prompts sent before the breakdown existed
                were never traced, and a run is recorded from the moment it starts.
              </Typography>
            </DynamicGlassPanel>
          )}

          {record.events.length > 0 && runs.length === 0 && (
            <DynamicGlassPanel sx={{ p: 2, borderRadius: 2.5 }}>
              <Typography sx={{ fontSize: "12.5px", color: theme.TEXT_SECONDARY_CHAT }}>
                No steps of this kind were recorded.
              </Typography>
            </DynamicGlassPanel>
          )}

          {runs.map((run) => (
            <RunBlock
              key={run.turnId || `run-${run.index}`}
              run={run}
              workflowId={workflowId}
              expandedIds={expandedIds}
              onToggle={toggle}
              openResultId={openResultId}
              onOpenResult={setOpenResultId}
              onCloseResult={() => setOpenResultId(null)}
            />
          ))}
        </>
      )}
    </Box>
  )
}
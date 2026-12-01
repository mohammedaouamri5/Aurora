import { useEffect, useRef, useState } from "react"
import { useDispatch, useSelector } from "react-redux"
import { Box, Typography, CircularProgress } from "@mui/material"
import { AutoAwesome as AutoAwesomeIcon, Bolt as BoltIcon } from "@mui/icons-material"
import { useTheme } from "../hooks/use-theme"
import { WorkflowSidebar } from "../components/agent/workflow-sidebar.jsx"
import { RunConsole } from "../components/agent/run-console.jsx"
import { AgentInput } from "../components/agent/agent-input.jsx"
import { MessageFormatter } from "../components/messages/message-formatter.jsx"
import {
  CreateWorkflow,
  DeleteWorkflow,
  GetModels,
  GetWorkflowTurns,
  GetWorkflows,
  streamDone,
  streamErrored,
  streamSkill,
  streamStarted,
  streamAppended,
  userTurnAdded,
} from "../redux/workflowsSlice"

const url = import.meta.env.VITE_BACK_END_URL

function parseSSE(raw) {
  let event = "message"
  const dataLines = []
  for (const line of raw.split("\n")) {
    if (line.startsWith("event:")) event = line.slice(6).trim()
    else if (line.startsWith("data:")) dataLines.push(line.slice(5).trimStart())
  }
  if (!dataLines.length) return null
  let data = dataLines.join("\n")
  try {
    data = JSON.parse(data)
  } catch {
    /* keep raw string */
  }
  return { event, data }
}

export default function Agent() {
  const { theme } = useTheme()
  const dispatch = useDispatch()
  const { list, turns, models, defaultModel, streaming, delta, skillsUsed } = useSelector((s) => s.workflows)
  const [selectedId, setSelectedId] = useState(null)
  const [input, setInput] = useState("")
  const [model, setModel] = useState("")
  const abortRef = useRef(null)
  const scrollRef = useRef(null)

  useEffect(() => {
    dispatch(GetModels())
    dispatch(GetWorkflows())
  }, [dispatch])

  useEffect(() => {
    if (selectedId && !turns[selectedId]) dispatch(GetWorkflowTurns({ workflowId: selectedId }))
  }, [selectedId, turns, dispatch])

  useEffect(() => {
    const el = scrollRef.current
    if (el) el.scrollTo({ top: el.scrollHeight, behavior: "smooth" })
  }, [turns, delta, streaming])

  const selected = list.find((wf) => wf.workflowId === selectedId)

  const handleNew = async () => {
    if (streaming) return
    try {
      const wf = await dispatch(CreateWorkflow({})).unwrap()
      setSelectedId(wf.workflowId)
    } catch (err) {
      console.error(err)
    }
  }

  const handleDelete = async (id) => {
    if (streaming) return
    await dispatch(DeleteWorkflow({ workflowId: id }))
    if (selectedId === id) setSelectedId(null)
  }

  const handleSend = async () => {
    const text = input.trim()
    if (!text || streaming) return

    let wfId = selectedId
    if (!wfId) {
      try {
        const wf = await dispatch(CreateWorkflow({})).unwrap()
        wfId = wf.workflowId
        setSelectedId(wfId)
      } catch (err) {
        return
      }
    }

    setInput("")
    dispatch(
      userTurnAdded({
        workflowId: wfId,
        turn: {
          id: `user-${Date.now()}`,
          role: "user",
          content: text,
          skills: [],
          createdAt: new Date().toISOString(),
        },
      })
    )
    dispatch(streamStarted({ workflowId: wfId }))

    const controller = new AbortController()
    abortRef.current = controller
    try {
      const res = await fetch(`${url}/api/v1/agent/stream`, {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          Authorization: localStorage.getItem("token") || "",
        },
        body: JSON.stringify({
          workflowId: wfId,
          text,
          model: model || null,
        }),
        signal: controller.signal,
      })
      if (!res.ok || !res.body) throw new Error(`stream failed (${res.status})`)

      const reader = res.body.getReader()
      const decoder = new TextDecoder()
      let buffer = ""
      for (;;) {
        const { value, done } = await reader.read()
        if (done) break
        buffer += decoder.decode(value, { stream: true })
        let idx
        while ((idx = buffer.indexOf("\n\n")) !== -1) {
          const raw = buffer.slice(0, idx)
          buffer = buffer.slice(idx + 2)
          const evt = parseSSE(raw)
          if (!evt) continue
          if (evt.event === "delta") {
            dispatch(streamAppended({ token: evt.data?.token ?? "" }))
          } else if (evt.event === "skill") {
            dispatch(streamSkill({ name: evt.data?.name }))
          } else if (evt.event === "done") {
            dispatch(
              streamDone({
                workflowId: evt.data?.workflowId ?? wfId,
                content: evt.data?.content ?? "",
                skillsUsed: evt.data?.skillsUsed ?? [],
              })
            )
          } else if (evt.event === "error") {
            dispatch(streamErrored(evt.data?.message || "run failed"))
          }
        }
      }
    } catch (err) {
      if (err.name !== "AbortError") dispatch(streamErrored(err.message || "run failed"))
    }
  }

  const handleStop = () => {
    abortRef.current?.abort()
    dispatch(streamErrored("stopped"))
  }

  const activeTurns = selectedId ? turns[selectedId] || [] : []
  const showEmpty = activeTurns.length === 0 && !streaming

  const SkillChips = ({ names }) =>
    names && names.length ? (
      <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.6, mt: 1 }}>
        {names.map((name) => (
          <Box
            key={name}
            sx={{
              display: "flex",
              alignItems: "center",
              gap: 0.4,
              px: 1,
              py: 0.3,
              borderRadius: 10,
              fontSize: "11px",
              fontWeight: 600,
              bgcolor: `${theme.AURORA_PRIMARY}18`,
              border: `1px solid ${theme.AURORA_PRIMARY}45`,
              color: theme.AURORA_PRIMARY,
            }}
          >
            <BoltIcon sx={{ fontSize: 12 }} />
            {name}
          </Box>
        ))}
      </Box>
    ) : null

  return (
    <Box
      sx={{
        height: "100%",
        width: "100%",
        p: 2,
        gap: 2,
        display: "flex",
        boxSizing: "border-box",
        overflow: "hidden",
      }}
    >
      <WorkflowSidebar
        workflows={list}
        selectedId={selectedId}
        onSelect={setSelectedId}
        onNew={handleNew}
        onDelete={handleDelete}
        models={models}
        defaultModel={defaultModel}
        selectedModel={model}
        onSelectModel={setModel}
        disabled={streaming}
      />

      <Box sx={{ flex: 1, minWidth: 0, height: "100%", display: "flex", flexDirection: "column", gap: 1.5 }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1.5, px: 1 }}>
          <AutoAwesomeIcon sx={{ color: theme.AURORA_PRIMARY, fontSize: 22 }} />
          <Typography sx={{ color: theme.TEXT_PRIMARY, fontWeight: 700, fontSize: "17px", textShadow: `0 0 15px ${theme.AURORA_PRIMARY}50` }}>
            {selected?.title || "Agent Studio"}
          </Typography>
          {(model || defaultModel) && (
            <Typography sx={{ color: theme.TEXT_SECONDARY_CHAT, fontSize: "12px", fontFamily: "monospace" }}>
              {model || defaultModel}
            </Typography>
          )}
          {streaming && (
            <Box sx={{ display: "flex", alignItems: "center", gap: 0.8, ml: 1, px: 1.2, py: 0.4, borderRadius: 10, bgcolor: `${theme.AURORA_ACCENT}18`, border: `1px solid ${theme.AURORA_ACCENT}50` }}>
              <Box sx={{ width: 7, height: 7, borderRadius: "50%", bgcolor: theme.AURORA_ACCENT, animation: "auroraPulse 1s ease-in-out infinite", "@keyframes auroraPulse": { "0%,100%": { opacity: 0.3 }, "50%": { opacity: 1 } } }} />
              <Typography sx={{ color: theme.AURORA_ACCENT, fontSize: "12px", fontWeight: 600 }}>Streaming</Typography>
            </Box>
          )}
        </Box>

        <RunConsole skillsUsed={skillsUsed} streaming={streaming} />

        <Box ref={scrollRef} sx={{ flex: 1, minHeight: 0, overflowY: "auto", pr: 0.5 }}>
          {showEmpty && (
            <Box sx={{ height: "100%", display: "flex", flexDirection: "column", alignItems: "center", justifyContent: "center", gap: 1.5, color: theme.TEXT_SECONDARY_CHAT }}>
              <AutoAwesomeIcon sx={{ fontSize: 46, color: theme.AURORA_PRIMARY, opacity: 0.7 }} />
              <Typography sx={{ fontWeight: 600, fontSize: "16px", color: theme.TEXT_PRIMARY }}>
                Start a workflow
              </Typography>
              <Typography sx={{ fontSize: "13px", maxWidth: 380, textAlign: "center" }}>
                Pick a workflow on the left, choose a model, and ask away. Responses stream in live.
              </Typography>
            </Box>
          )}

          {activeTurns.map((turn) =>
            turn.role === "user" || turn.role === "human" ? (
              <Box key={turn.id} sx={{ display: "flex", justifyContent: "flex-end", mb: 2 }}>
                <Box
                  sx={{
                    maxWidth: "76%",
                    p: 1.6,
                    borderRadius: 2.5,
                    borderTopRightRadius: 6,
                    background: `linear-gradient(135deg, ${theme.AURORA_PRIMARY}, ${theme.AURORA_SECONDARY})`,
                    color: "#fff",
                    boxShadow: `0 4px 20px ${theme.AURORA_PRIMARY}35`,
                    whiteSpace: "pre-wrap",
                    fontSize: "14px",
                    lineHeight: 1.5,
                  }}
                >
                  {turn.content}
                </Box>
              </Box>
            ) : (
              <Box key={turn.id} sx={{ display: "flex", justifyContent: "flex-start", mb: 2 }}>
                <Box sx={{ maxWidth: "82%", minWidth: 0 }}>
                  <Box
                    sx={{
                      p: 1.6,
                      borderRadius: 2.5,
                      borderTopLeftRadius: 6,
                      bgcolor: theme.MESSAGE_ASSISTANT_BG,
                      border: `1px solid ${theme.BORDER_COLOR}`,
                      backdropFilter: "blur(12px)",
                      fontSize: "14px",
                      lineHeight: 1.6,
                    }}
                  >
                    <MessageFormatter content={turn.content} />
                  </Box>
                  <SkillChips names={turn.skills} />
                </Box>
              </Box>
            )
          )}

          {selectedId && !turns[selectedId] && !streaming && (
            <Box sx={{ display: "flex", justifyContent: "center", p: 3 }}>
              <CircularProgress size={20} sx={{ color: theme.AURORA_PRIMARY }} />
            </Box>
          )}

          {streaming && (
            <Box sx={{ display: "flex", justifyContent: "flex-start", mb: 2 }}>
              <Box sx={{ maxWidth: "82%", minWidth: 0 }}>
                <Box
                  sx={{
                    p: 1.6,
                    borderRadius: 2.5,
                    borderTopLeftRadius: 6,
                    bgcolor: theme.MESSAGE_ASSISTANT_BG,
                    border: `1px solid ${theme.AURORA_PRIMARY}45`,
                    backdropFilter: "blur(12px)",
                    boxShadow: `0 0 18px ${theme.AURORA_PRIMARY}18`,
                  }}
                >
                  {delta ? (
                    <MessageFormatter content={delta} />
                  ) : (
                    <Box sx={{ display: "flex", gap: 0.7 }}>
                      {[0, 1, 2].map((i) => (
                        <Box
                          key={i}
                          sx={{
                            width: 7,
                            height: 7,
                            borderRadius: "50%",
                            bgcolor: theme.AURORA_PRIMARY,
                            animation: `auroraDots 1s ease-in-out ${i * 0.15}s infinite`,
                            "@keyframes auroraDots": { "0%,100%": { opacity: 0.25 }, "50%": { opacity: 1 } },
                          }}
                        />
                      ))}
                    </Box>
                  )}
                  {delta && (
                    <Box
                      sx={{
                        mt: 1.2,
                        height: 3,
                        width: 14,
                        borderRadius: 2,
                        bgcolor: theme.AURORA_PRIMARY,
                        animation: "auroraBlink 0.8s steps(2) infinite",
                        "@keyframes auroraBlink": { "0%": { opacity: 0 }, "100%": { opacity: 1 } },
                      }}
                    />
                  )}
                </Box>
              </Box>
            </Box>
          )}
        </Box>

        <AgentInput
          value={input}
          onChange={setInput}
          onSend={handleSend}
          streaming={streaming}
          onStop={handleStop}
        />
      </Box>
    </Box>
  )
}
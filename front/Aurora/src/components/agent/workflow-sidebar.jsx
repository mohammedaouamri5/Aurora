import { Box, Typography, IconButton, ButtonBase, Tooltip, MenuItem, Select } from "@mui/material"
import {
  Add as AddIcon,
  DeleteOutline as DeleteIcon,
  AutoAwesome as AutoAwesomeIcon,
  Workspaces as WorkspacesIcon,
  Bolt as BoltIcon,
  AccountTree as AccountTreeIcon,
} from "@mui/icons-material"
import { useNavigate } from "react-router-dom"
import { useTheme } from "../../hooks/use-theme"
import { DynamicGlassPanel } from "../aurora/dynamic-glass-panel.jsx"

function timeAgo(value) {
  if (!value) return ""
  const ms = Date.now() - new Date(value).getTime()
  const mins = Math.floor(ms / 60000)
  if (mins < 1) return "just now"
  if (mins < 60) return `${mins}m`
  const hours = Math.floor(mins / 60)
  if (hours < 24) return `${hours}h`
  return `${Math.floor(hours / 24)}d`
}

export function WorkflowSidebar({
  workflows,
  selectedId,
  onSelect,
  onNew,
  onDelete,
  models,
  defaultModel,
  selectedModel,
  onSelectModel,
  disabled,
}) {
  const { theme } = useTheme()
  const navigate = useNavigate()

  return (
    <DynamicGlassPanel
      variant="sidebar"
      sx={{ width: 280, minWidth: 280, height: "100%", borderRadius: 2, display: "flex", flexDirection: "column", overflow: "hidden" }}
    >
      <Box sx={{ p: 2, display: "flex", flexDirection: "column", gap: 1.5 }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
          <AutoAwesomeIcon sx={{ color: theme.AURORA_PRIMARY }} />
          <Typography sx={{ fontWeight: 700, color: theme.TEXT_PRIMARY, fontSize: "16px", textShadow: `0 0 15px ${theme.AURORA_PRIMARY}60` }}>
            Agent Studio
          </Typography>
        </Box>
        <ButtonBase
          onClick={onNew}
          disabled={disabled}
          sx={{
            width: "100%",
            py: 1.2,
            borderRadius: 2,
            background: `linear-gradient(135deg, ${theme.AURORA_PRIMARY}, ${theme.AURORA_SECONDARY})`,
            color: "#fff",
            fontWeight: 600,
            gap: 1,
            boxShadow: `0 4px 20px ${theme.AURORA_PRIMARY}40`,
            "&:hover": { boxShadow: `0 4px 26px ${theme.AURORA_PRIMARY}60` },
            "&.Mui-disabled": { opacity: 0.5 },
          }}
        >
          <AddIcon sx={{ fontSize: 18 }} />
          New workflow
        </ButtonBase>
      </Box>

      <Typography sx={{ px: 2, pb: 0.5, fontSize: "11px", letterSpacing: "0.08em", textTransform: "uppercase", color: theme.TEXT_SECONDARY_CHAT, fontWeight: 600 }}>
        Workflows
      </Typography>

      <Box sx={{ flex: 1, overflowY: "auto", px: 1.5, py: 0.5, display: "flex", flexDirection: "column", gap: 0.5 }}>
        {workflows.length === 0 && (
          <Typography sx={{ px: 1, py: 2, color: theme.TEXT_SECONDARY_CHAT, fontSize: "13px" }}>
            No workflows yet — start one with the button above.
          </Typography>
        )}
        {workflows.map((wf) => {
          const active = wf.workflowId === selectedId
          return (
            <Box
              key={wf.workflowId}
              onClick={() => !disabled && onSelect(wf.workflowId)}
              sx={{
                display: "flex",
                alignItems: "center",
                gap: 1,
                px: 1.5,
                py: 1,
                borderRadius: 1.5,
                cursor: disabled ? "default" : "pointer",
                bgcolor: active ? `${theme.AURORA_PRIMARY}14` : "transparent",
                border: active ? `1px solid ${theme.AURORA_PRIMARY}50` : `1px solid transparent`,
                boxShadow: active ? `0 0 15px ${theme.AURORA_PRIMARY}25` : "none",
                "&:hover": { bgcolor: active ? `${theme.AURORA_PRIMARY}18` : theme.SIDEBAR_HOVER },
              }}
            >
              <WorkspacesIcon sx={{ fontSize: 17, color: active ? theme.AURORA_PRIMARY : theme.TEXT_SECONDARY_CHAT }} />
              <Box sx={{ minWidth: 0, flex: 1 }}>
                <Typography sx={{ color: active ? theme.AURORA_PRIMARY : theme.TEXT_PRIMARY, fontSize: "13px", fontWeight: 500, whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                  {wf.title || "Untitled"}
                </Typography>
                <Typography sx={{ color: theme.TEXT_SECONDARY_CHAT, fontSize: "11px" }}>
                  {timeAgo(wf.createdAt)}
                </Typography>
              </Box>
              {active && (
                <>
                  {/* Reading before writing: the breakdown is what you look at
                      when a run went wrong, and a button that appears only once
                      the workflow is selected keeps it off every other row. */}
                  <Tooltip title="Break the workflow down" arrow>
                    <IconButton
                      size="small"
                      onClick={(e) => {
                        e.stopPropagation()
                        navigate(`/agent/${wf.workflowId}/trace`)
                      }}
                      sx={{ color: theme.TEXT_SECONDARY_CHAT, "&:hover": { color: theme.AURORA_PRIMARY } }}
                    >
                      <AccountTreeIcon sx={{ fontSize: 16 }} />
                    </IconButton>
                  </Tooltip>
                  <Tooltip title="Delete workflow" arrow>
                    <IconButton
                      size="small"
                      onClick={(e) => { e.stopPropagation(); onDelete(wf.workflowId) }}
                      sx={{ color: theme.TEXT_SECONDARY_CHAT, "&:hover": { color: "#ff6b6b" } }}
                    >
                      <DeleteIcon sx={{ fontSize: 16 }} />
                    </IconButton>
                  </Tooltip>
                </>
              )}
            </Box>
          )
        })}
      </Box>

      <Box sx={{ borderTop: `1px solid ${theme.BORDER_COLOR}`, p: 2, display: "flex", flexDirection: "column", gap: 1 }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
          <BoltIcon sx={{ fontSize: 15, color: theme.AURORA_ACCENT }} />
          <Typography sx={{ fontSize: "11px", letterSpacing: "0.08em", textTransform: "uppercase", color: theme.TEXT_SECONDARY_CHAT, fontWeight: 600 }}>
            Model
          </Typography>
        </Box>
        {/* Empty means /models has not answered yet (or the allowlist is unset):
            a disabled select is honest, a select guessing a model is not. */}
        <Select
          value={selectedModel || ""}
          onChange={(e) => onSelectModel(e.target.value)}
          disabled={disabled || models.length === 0}
          size="small"
          displayEmpty
          sx={{
            fontSize: "12px",
            bgcolor: theme.SIDEBAR_HOVER,
            border: `1px solid ${theme.BORDER_COLOR}`,
            "& .MuiSelect-select": { py: 0.8 },
          }}
        >
          {models.length === 0 && (
            <MenuItem value="" disabled>
              <em>unavailable</em>
            </MenuItem>
          )}
          {models.map((name) => (
            <MenuItem key={name} value={name}>
              {name}
              {name === defaultModel ? " (default)" : ""}
            </MenuItem>
          ))}
        </Select>
        <Typography sx={{ fontSize: "11px", color: theme.TEXT_SECONDARY_CHAT, lineHeight: 1.4 }}>
          Must support tool calling. The agent binds its tools on every turn.
        </Typography>
      </Box>
    </DynamicGlassPanel>
  )
}
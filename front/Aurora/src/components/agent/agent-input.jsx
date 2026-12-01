import { useRef, useEffect } from "react"
import { Box, TextField, ButtonBase } from "@mui/material"
import { Send as SendIcon, Stop as StopIcon } from "@mui/icons-material"
import { useTheme } from "../../hooks/use-theme"
import { DynamicGlassPanel } from "../aurora/dynamic-glass-panel.jsx"

export function AgentInput({ value, onChange, onSend, streaming, onStop }) {
  const { theme } = useTheme()

  const handleKeyDown = (e) => {
    if (e.key === "Enter" && !e.shiftKey) {
      e.preventDefault()
      if (value.trim() && !streaming) onSend()
    }
  }

  return (
    <DynamicGlassPanel
      variant="input"
      sx={{
        p: 1.5,
        display: "flex",
        alignItems: "flex-end",
        gap: 1.5,
        borderRadius: 2.5,
        boxShadow: `0 8px 40px rgba(0,0,0,0.35), 0 0 20px ${theme.AURORA_PRIMARY}15`,
      }}
    >
      <TextField
        value={value}
        onChange={(e) => onChange(e.target.value)}
        onKeyDown={handleKeyDown}
        placeholder={streaming ? "Agent is running…" : "Ask your agent to do something…"}
        multiline
        minRows={1}
        maxRows={6}
        fullWidth
        InputProps={{ disableUnderline: true }}
        sx={{
          "& .MuiInputBase-root": {
            color: theme.TEXT_PRIMARY,
            bgcolor: "transparent",
            fontSize: "14px",
            p: 1,
          },
          "& .MuiInputBase-input::placeholder": { color: theme.TEXT_SECONDARY_CHAT, opacity: 1 },
        }}
      />
      {streaming ? (
        <ButtonBase
          onClick={onStop}
          sx={{
            p: 1.3,
            borderRadius: 2,
            bgcolor: `${theme.AURORA_ACCENT}22`,
            border: `1px solid ${theme.AURORA_ACCENT}60`,
            color: theme.AURORA_ACCENT,
            "&:hover": { bgcolor: `${theme.AURORA_ACCENT}30` },
          }}
        >
          <StopIcon />
        </ButtonBase>
      ) : (
        <ButtonBase
          onClick={onSend}
          disabled={!value.trim()}
          sx={{
            p: 1.3,
            borderRadius: 2,
            background: `linear-gradient(135deg, ${theme.AURORA_PRIMARY}, ${theme.AURORA_SECONDARY})`,
            color: "#fff",
            boxShadow: `0 4px 18px ${theme.AURORA_PRIMARY}40`,
            "&:hover": { boxShadow: `0 4px 24px ${theme.AURORA_PRIMARY}60` },
            "&.Mui-disabled": { opacity: 0.4 },
          }}
        >
          <SendIcon sx={{ fontSize: 20 }} />
        </ButtonBase>
      )}
    </DynamicGlassPanel>
  )
}
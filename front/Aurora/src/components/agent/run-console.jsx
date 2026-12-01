import { Box, Typography } from "@mui/material"
import { Bolt as BoltIcon } from "@mui/icons-material"
import { useTheme } from "../../hooks/use-theme"

export function RunConsole({ skillsUsed, streaming }) {
  const { theme } = useTheme()

  if (!streaming && skillsUsed.length === 0) return null

  return (
    <Box
      sx={{
        display: "flex",
        alignItems: "center",
        gap: 1,
        px: 2,
        py: 1,
        borderRadius: 2,
        bgcolor: `${theme.AURORA_ACCENT}0d`,
        border: `1px solid ${theme.AURORA_ACCENT}30`,
        flexWrap: "wrap",
      }}
    >
      {streaming && (
        <Box sx={{ display: "flex", alignItems: "center", gap: 1 }}>
          <Box
            sx={{
              width: 8,
              height: 8,
              borderRadius: "50%",
              bgcolor: theme.AURORA_ACCENT,
              animation: "aurora-pulse 1.2s ease-in-out infinite",
              "@keyframes aurora-pulse": { "0%,100%": { opacity: 0.3 }, "50%": { opacity: 1 } },
            }}
          />
          <Typography sx={{ color: theme.TEXT_SECONDARY_CHAT, fontSize: "12px", fontWeight: 600 }}>
            Running…
          </Typography>
        </Box>
      )}

      {skillsUsed.map((name) => (
        <Box
          key={name}
          sx={{
            display: "flex",
            alignItems: "center",
            gap: 0.6,
            px: 1.2,
            py: 0.4,
            borderRadius: 10,
            bgcolor: `${theme.AURORA_PRIMARY}1a`,
            border: `1px solid ${theme.AURORA_PRIMARY}45`,
            color: theme.AURORA_PRIMARY,
            fontSize: "12px",
            fontWeight: 600,
          }}
        >
          <BoltIcon sx={{ fontSize: 13 }} />
          {name}
        </Box>
      ))}
    </Box>
  )
}
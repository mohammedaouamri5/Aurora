import { Box, ListItemButton, ListItemText, Avatar, Typography, IconButton, Tooltip } from "@mui/material"
import { Person as PersonIcon, Logout as LogoutIcon } from "@mui/icons-material"
import { useTheme } from "../../hooks/use-theme"
import { useDispatch, useSelector } from "react-redux"
import { useNavigate } from "react-router-dom"
import { logout as logoutAction } from "../../redux/authSlice"

const url = import.meta.env.VITE_BACK_END_URL

export function SidebarFooter() {
  const { theme } = useTheme()
  const dispatch = useDispatch()
  const navigate = useNavigate()
  const user = useSelector((state) => state.auth.user)

  const displayName = user?.Name || user?.name || "Aurora User"

  const handleLogout = async () => {
    try {
      await fetch(`${url}/api/auth/logout`, {
        method: "POST",
        headers: { Authorization: localStorage.getItem("token") || "" },
      })
    } catch {
      // session is cleared client-side regardless of the server response
    }
    dispatch({ type: "WSM_DISCONNECT" })
    dispatch({ type: "WST_DISCONNECT" })
    dispatch(logoutAction())
    navigate("/login", { replace: true })
  }

  return (
    <Box sx={{ borderTop: `1px solid ${theme.BORDER_COLOR}`, p: 2 }}>
      <Box
        sx={{
          display: "flex",
          alignItems: "center",
          gap: 0.5,
        }}
      >
        <ListItemButton
          sx={{
            flex: 1,
            borderRadius: 1,
            color: theme.TEXT_PRIMARY,
            "&:hover": {
              bgcolor: theme.SIDEBAR_HOVER,
            },
          }}
        >
          <Avatar
            sx={{
              width: 24,
              height: 24,
              mr: 2,
              bgcolor: theme.AURORA_PRIMARY,
              fontSize: "12px",
            }}
          >
            <PersonIcon sx={{ fontSize: 14 }} />
          </Avatar>
          <ListItemText
            primary={
              <Typography
                sx={{
                  fontSize: "14px",
                  fontWeight: 400,
                  overflow: "hidden",
                  textOverflow: "ellipsis",
                  whiteSpace: "nowrap",
                }}
              >
                {displayName}
              </Typography>
            }
          />
        </ListItemButton>
        <Tooltip title="Log out">
          <IconButton
            onClick={handleLogout}
            size="small"
            sx={{
              color: theme.TEXT_SECONDARY,
              "&:hover": {
                bgcolor: `${theme.AURORA_PRIMARY}20`,
                boxShadow: `0 0 10px ${theme.AURORA_PRIMARY}40`,
                color: theme.AURORA_PRIMARY,
              },
            }}
          >
            <LogoutIcon sx={{ fontSize: 18 }} />
          </IconButton>
        </Tooltip>
      </Box>
    </Box>
  )
}
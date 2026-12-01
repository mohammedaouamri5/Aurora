import { useEffect, useMemo, useState } from "react"
import {
  Box,
  Typography,
  FormControl,
  InputLabel,
  Select,
  MenuItem,
  Button,
  CircularProgress,
  Alert,
} from "@mui/material"
import SaveOutlinedIcon from "@mui/icons-material/SaveOutlined"
import axios from "axios"
import { useDispatch, useSelector } from "react-redux"
import { useTheme } from "../hooks/use-theme"
import { refreshSession } from "../redux/authSlice"

const url = import.meta.env.VITE_BACK_END_URL
const PROVIDERS = ["ollama", "studio"]

export default function Settings() {
  const { theme } = useTheme()
  const dispatch = useDispatch()
  const { user, accessToken } = useSelector((state) => state.auth)

  const saved = {
    provider: user?.LLMProvider || user?.llmProvider || "ollama",
    chat: user?.ChatModel || user?.chatModel || "qwen3:0.6b",
    title: user?.TitleModel || user?.titleModel || "qwen3:0.6b",
  }

  const [provider, setProvider] = useState(saved.provider)
  const [chatModel, setChatModel] = useState(saved.chat)
  const [titleModel, setTitleModel] = useState(saved.title)
  const [models, setModels] = useState([])
  const [loading, setLoading] = useState(true)
  const [saving, setSaving] = useState(false)
  const [status, setStatus] = useState(null)

  useEffect(() => {
    let active = true
    setLoading(true)
    axios
      .get(`${url}/api/v1/llm/models`, {
        headers: { Authorization: `Bearer ${accessToken}` },
      })
      .then((res) => {
        if (active) setModels(res.data?.models || [])
      })
      .catch(() => {
        if (active) setStatus({ kind: "error", text: "Could not load models" })
      })
      .finally(() => {
        if (active) setLoading(false)
      })
    return () => {
      active = false
    }
  }, [accessToken])

  const providerModels = useMemo(
    () =>
      models.filter((m) => m.provider === provider).map((m) => m.name),
    [models, provider]
  )

  const handleSave = async () => {
    setSaving(true)
    setStatus(null)
    try {
      await axios.patch(
        `${url}/api/auth/me`,
        {
          llmProvider: provider,
          chatModel,
          titleModel,
        },
        { headers: { Authorization: `Bearer ${accessToken}` } }
      )
      await dispatch(refreshSession()).unwrap()
      setStatus({ kind: "success", text: "Model settings saved" })
    } catch (err) {
      setStatus({
        kind: "error",
        text: err.response?.data?.error || "Could not save settings",
      })
    } finally {
      setSaving(false)
    }
  }

  return (
    <Box
      sx={{
        width: "60%",
        display: "flex",
        flexDirection: "column",
        gap: 2,
        position: "relative",
        bgcolor: "transparent",
        margin: "0 auto",
        marginTop: "6vh",
      }}
    >
      <Box
        sx={{
          display: "flex",
          flexDirection: "column",
          gap: 2,
          bgcolor: theme.CHAT_BG,
          borderRadius: 2,
          padding: 3,
        }}
      >
        <Typography variant="h6" sx={{ color: theme.TEXT_PRIMARY, fontWeight: 600 }}>
          Model Settings
        </Typography>

        {status && (
          <Alert severity={status.kind === "success" ? "success" : "error"}>
            {status.text}
          </Alert>
        )}

        {loading ? (
          <Box sx={{ display: "flex", justifyContent: "center", py: 4 }}>
            <CircularProgress />
          </Box>
        ) : (
          <>
            <FormControl fullWidth>
              <InputLabel>LLM Provider</InputLabel>
              <Select
                label="LLM Provider"
                value={provider}
                onChange={(e) => setProvider(e.target.value)}
              >
                {PROVIDERS.map((p) => (
                  <MenuItem key={p} value={p}>
                    {p}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>

            <FormControl fullWidth>
              <InputLabel>Chat Model</InputLabel>
              <Select
                label="Chat Model"
                value={providerModels.includes(chatModel) ? chatModel : ""}
                onChange={(e) => setChatModel(e.target.value)}
              >
                {providerModels.map((name) => (
                  <MenuItem key={name} value={name}>
                    {name}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>

            <FormControl fullWidth>
              <InputLabel>Title Model</InputLabel>
              <Select
                label="Title Model"
                value={providerModels.includes(titleModel) ? titleModel : ""}
                onChange={(e) => setTitleModel(e.target.value)}
              >
                {providerModels.map((name) => (
                  <MenuItem key={name} value={name}>
                    {name}
                  </MenuItem>
                ))}
              </Select>
            </FormControl>

            <Button
              variant="contained"
              startIcon={<SaveOutlinedIcon />}
              onClick={handleSave}
              disabled={saving}
              sx={{
                alignSelf: "flex-start",
                bgcolor: theme.AURORA_PRIMARY,
                "&:hover": { bgcolor: theme.AURORA_PRIMARY },
                boxShadow: `0 0 15px ${theme.AURORA_PRIMARY}40`,
              }}
            >
              {saving ? "Saving..." : "Save"}
            </Button>
          </>
        )}
      </Box>
    </Box>
  )
}
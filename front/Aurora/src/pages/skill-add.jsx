import { useEffect, useState } from "react"
import { useDispatch, useSelector } from "react-redux"
import { useNavigate, useSearchParams } from "react-router-dom"
import {
  Alert,
  Box,
  Button,
  CircularProgress,
  IconButton,
  TextField,
  Typography,
} from "@mui/material"
import {
  Add as AddIcon,
  Close as CloseIcon,
  Save as SaveIcon,
} from "@mui/icons-material"
import { useTheme } from "../hooks/use-theme"
import {
  BrowseSkillIndex,
  DeprecateSkill,
  RegisterSkill,
  clearError,
  clearSavedSkill,
} from "../redux/skillsSlice"

const RESERVED_IDS = ["fetch_tools", "invoke_tool", "tool_result"]

const textFieldStyle = (theme) => ({
  "& .MuiOutlinedInput-root": {
    "& fieldset": { borderColor: theme.BORDER_COLOR },
    "&:hover fieldset": { borderColor: theme.AURORA_PRIMARY },
    "&.Mui-focused fieldset": { borderColor: theme.AURORA_PRIMARY },
  },
})

const EMPTY = {
  skill_id: "",
  name: "",
  description: "",
  purpose: "",
  executor_url: "",
  input_schema: '{\n  "type": "object",\n  "properties": {}\n}',
  tags: "",
  examples: [],
}

export default function SkillAdd() {
  const { theme } = useTheme()
  const navigate = useNavigate()
  const dispatch = useDispatch()
  const [params] = useSearchParams()
  const editingId = params.get("edit")

  const { saving, savedSkillId, error } = useSelector((state) => state.skills)

  const [form, setForm] = useState(EMPTY)
  const [draftExample, setDraftExample] = useState("")
  const [loading, setLoading] = useState(Boolean(editingId))

  const set = (field) => (event) =>
    setForm((prev) => ({ ...prev, [field]: event.target.value }));

  // Editing pre-fills from the browsed index rather than a second detail call:
  // the index already carries the id, name, description, tags and phrasings,
  // which is everything this form edits.
  useEffect(() => {
    if (!editingId) {
      setForm(EMPTY);
      return;
    }
    let active = true;
    setLoading(true);
    dispatch(BrowseSkillIndex())
      .unwrap()
      .then((data) => {
        if (!active) return;
        const found = (data?.skills || []).find((s) => s.skill_id === editingId);
        if (found) {
          setForm({
            ...EMPTY,
            skill_id: found.skill_id,
            name: found.name,
            description: found.description,
            tags: (found.tags || []).join(", "),
            examples: found.examples || [],
          });
        }
      })
      .catch(() => {})
      .finally(() => active && setLoading(false));
    return () => {
      active = false;
    };
  }, [dispatch, editingId]);

  // Saved skills are announced once, then cleared, so returning to this page
  // later does not re-show a stale success message.
  useEffect(() => {
    if (savedSkillId) {
      const id = savedSkillId;
      dispatch(clearSavedSkill());
      navigate(`/skills?added=${encodeURIComponent(id)}`);
    }
  }, [savedSkillId, dispatch, navigate]);

  useEffect(() => () => dispatch(clearError()), [dispatch]);

  const addExample = () => {
    const phrase = draftExample.trim();
    if (!phrase) return;
    if (form.examples.includes(phrase)) {
      setDraftExample("");
      return;
    }
    setForm((prev) => ({ ...prev, examples: [...prev.examples, phrase] }));
    setDraftExample("");
  };

  const removeExample = (phrase) =>
    setForm((prev) => ({ ...prev, examples: prev.examples.filter((p) => p !== phrase) }));

  const handleSubmit = async () => {
    let inputSchema = {};
    try {
      inputSchema = form.input_schema.trim()
        ? JSON.parse(form.input_schema)
        : {};
    } catch {
      dispatch({
        type: "skills/register/rejected",
        payload: "The input schema is not valid JSON.",
      });
      return;
    }

    const payload = {
      skill_id: form.skill_id.trim(),
      name: form.name.trim() || form.skill_id.trim(),
      description: form.description.trim(),
      purpose: form.purpose.trim() || null,
      runtime_type: "http",
      executor_url: form.executor_url.trim(),
      input_schema: inputSchema,
      tags: form.tags
        .split(",")
        .map((t) => t.trim())
        .filter(Boolean),
      examples: form.examples,
    };
    await dispatch(RegisterSkill(payload));
  };

  const handleDeprecate = async () => {
    const id = form.skill_id.trim();
    if (!id) return;
    await dispatch(DeprecateSkill(id));
    navigate("/skills");
  };

  const busy = saving || loading;

  return (
    <Box
      sx={{
        width: "70%",
        display: "flex",
        flexDirection: "column",
        gap: 2,
        position: "relative",
        bgcolor: "transparent",
        margin: "0 auto",
        marginTop: "6vh",
        pb: 4,
      }}
    >
      <Box>
        <Typography
          sx={{
            color: theme.TEXT_PRIMARY,
            fontWeight: 700,
            fontSize: "17px",
            textShadow: `0 0 15px ${theme.AURORA_PRIMARY}50`,
          }}
        >
          {editingId ? `Edit ${editingId}` : "Add a skill"}
        </Typography>
        <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY, mt: 0.3 }}>
          Every skill is an endpoint: it receives JSON on POST and the agent
          stores the reply. The agent ships with none, so this is how Aurora
          gains a capability.
        </Typography>
      </Box>

      <Box
        sx={{
          display: "flex",
          flexDirection: "column",
          gap: 2.5,
          bgcolor: theme.CHAT_BG,
          borderRadius: 2,
          padding: 3,
        }}
      >
        {error && <Alert severity="error">{error}</Alert>}

        {loading && (
          <Box sx={{ display: "flex", justifyContent: "center", py: 3 }}>
            <CircularProgress size={20} sx={{ color: theme.AURORA_PRIMARY }} />
          </Box>
        )}

        <Box sx={{ display: "flex", gap: 2, flexWrap: "wrap" }}>
          <TextField
            label="Skill id"
            required
            size="small"
            value={form.skill_id}
            onChange={set("skill_id")}
            disabled={busy || Boolean(editingId)}
            helperText={
              editingId
                ? "The id is the registry key and cannot change."
                : RESERVED_IDS.includes(form.skill_id.trim())
                ? "Reserved for a fixed meta-tool."
                : "Stable identifier, e.g. web-search."
            }
            error={RESERVED_IDS.includes(form.skill_id.trim())}
            sx={{ flex: 1, minWidth: 200, ...textFieldStyle(theme) }}
            InputProps={{ style: { color: theme.TEXT_PRIMARY } }}
            InputLabelProps={{ style: { color: theme.TEXT_SECONDARY } }}
          />
          <TextField
            label="Display name"
            size="small"
            value={form.name}
            onChange={set("name")}
            disabled={busy}
            helperText="Optional. Shown in the UI; defaults to the id."
            sx={{ flex: 1, minWidth: 200, ...textFieldStyle(theme) }}
            InputProps={{ style: { color: theme.TEXT_PRIMARY } }}
            InputLabelProps={{ style: { color: theme.TEXT_SECONDARY } }}
          />
        </Box>

        <TextField
          label="Description"
          required
          size="small"
          multiline
          minRows={2}
          value={form.description}
          onChange={set("description")}
          disabled={busy}
          helperText="One sentence on what it does. Also indexed, so write it for retrieval."
          sx={textFieldStyle(theme)}
          InputProps={{ style: { color: theme.TEXT_PRIMARY } }}
          InputLabelProps={{ style: { color: theme.TEXT_SECONDARY } }}
        />

        <TextField
          label="Purpose"
          size="small"
          value={form.purpose}
          onChange={set("purpose")}
          disabled={busy}
          helperText="Optional. When the model should reach for it."
          sx={textFieldStyle(theme)}
          InputProps={{ style: { color: theme.TEXT_PRIMARY } }}
          InputLabelProps={{ style: { color: theme.TEXT_SECONDARY } }}
        />

        <Box sx={{ display: "flex", gap: 2, flexWrap: "wrap" }}>
          <TextField
            label="Tags"
            size="small"
            value={form.tags}
            onChange={set("tags")}
            disabled={busy}
            helperText="Comma separated."
            sx={{ flex: 1, minWidth: 200, ...textFieldStyle(theme) }}
            InputProps={{ style: { color: theme.TEXT_PRIMARY } }}
            InputLabelProps={{ style: { color: theme.TEXT_SECONDARY } }}
          />
        </Box>

        {/* Every skill is an endpoint now, so this is not a branch -- it is the
            only way a skill can exist. */}
        <TextField
          label="Executor URL"
          required
          size="small"
          value={form.executor_url}
          onChange={set("executor_url")}
          disabled={busy}
          placeholder="http://127.0.0.1:9100/run"
          helperText="Where the agent posts the skill's arguments. Required."
          sx={textFieldStyle(theme)}
          InputProps={{ style: { color: theme.TEXT_PRIMARY } }}
          InputLabelProps={{ style: { color: theme.TEXT_SECONDARY } }}
        />

        <TextField
          label="Input schema (JSON)"
          size="small"
          multiline
          minRows={5}
          value={form.input_schema}
          onChange={set("input_schema")}
          disabled={busy}
          helperText="Shown to the model so it can build the arguments correctly."
          sx={textFieldStyle(theme)}
          InputProps={{
            style: {
              color: theme.TEXT_PRIMARY,
              fontFamily: "monospace",
              fontSize: "12.5px",
            },
          }}
          InputLabelProps={{ style: { color: theme.TEXT_SECONDARY } }}
        />

        {/* The phrasings are the highest-leverage field on the form: retrieval
            matches a user's wording against them, not against the description. */}
        <Box sx={{ display: "flex", flexDirection: "column", gap: 1 }}>
          <Typography
            sx={{
              fontSize: "11px",
              letterSpacing: "0.08em",
              textTransform: "uppercase",
              color: theme.TEXT_SECONDARY_CHAT,
              fontWeight: 600,
            }}
          >
            Retrieval phrasings
          </Typography>
          <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY }}>
            Each one is embedded as its own point. Write them the way a person
            would ask for the capability, not the way the tool describes itself.
          </Typography>

          <Box sx={{ display: "flex", gap: 1 }}>
            <TextField
              size="small"
              fullWidth
              placeholder="e.g. search the web for something"
              value={draftExample}
              onChange={(e) => setDraftExample(e.target.value)}
              onKeyDown={(e) => {
                if (e.key === "Enter") {
                  e.preventDefault();
                  addExample();
                }
              }}
              disabled={busy}
              sx={textFieldStyle(theme)}
              InputProps={{ style: { color: theme.TEXT_PRIMARY } }}
            />
            <Button
              variant="outlined"
              startIcon={<AddIcon />}
              onClick={addExample}
              disabled={busy || !draftExample.trim()}
              sx={{
                flexShrink: 0,
                borderColor: theme.UPLOADER_BUTTON_BG,
                color: theme.UPLOADER_BUTTON_BG,
                textTransform: "none",
                "&:hover": { bgcolor: `${theme.UPLOADER_BUTTON_BG}22` },
              }}
            >
              Add
            </Button>
          </Box>

          {form.examples.length === 0 ? (
            <Typography sx={{ fontSize: "12px", color: theme.RECORDING_RED }}>
              None yet. The skill will be reachable only by its description.
            </Typography>
          ) : (
            <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.8 }}>
              {form.examples.map((phrase) => (
                <Box
                  key={phrase}
                  sx={{
                    display: "flex",
                    alignItems: "center",
                    gap: 0.4,
                    px: 1,
                    py: 0.4,
                    borderRadius: 10,
                    fontSize: "11.5px",
                    fontWeight: 600,
                    bgcolor: `${theme.AURORA_PRIMARY}18`,
                    border: `1px solid ${theme.AURORA_PRIMARY}45`,
                    color: theme.AURORA_PRIMARY,
                  }}
                >
                  {phrase}
                  <IconButton
                    size="small"
                    onClick={() => removeExample(phrase)}
                    disabled={busy}
                    sx={{ p: 0, color: theme.AURORA_PRIMARY }}
                  >
                    <CloseIcon sx={{ fontSize: 13 }} />
                  </IconButton>
                </Box>
              ))}
            </Box>
          )}
        </Box>

        <Box sx={{ display: "flex", gap: 1.5, alignItems: "center", flexWrap: "wrap" }}>
          <Button
            variant="contained"
            startIcon={saving ? <CircularProgress size={14} color="inherit" /> : <SaveIcon />}
            onClick={handleSubmit}
            disabled={busy || !form.skill_id.trim() || !form.description.trim()}
            sx={{
              bgcolor: theme.AURORA_PRIMARY,
              "&:hover": { bgcolor: theme.AURORA_PRIMARY },
              boxShadow: `0 0 15px ${theme.AURORA_PRIMARY}40`,
              textTransform: "none",
            }}
          >
            {saving ? "Saving..." : editingId ? "Save changes" : "Register skill"}
          </Button>

          <Button
            variant="text"
            onClick={() => navigate("/skills")}
            disabled={busy}
            sx={{ color: theme.TEXT_SECONDARY, textTransform: "none" }}
          >
            Cancel
          </Button>

          {editingId && (
            <Button
              variant="text"
              onClick={handleDeprecate}
              disabled={busy}
              sx={{
                ml: "auto",
                color: theme.RECORDING_RED,
                textTransform: "none",
                "&:hover": { bgcolor: `${theme.RECORDING_RED}18` },
              }}
            >
              Deprecate
            </Button>
          )}
        </Box>

        {editingId && (
          <Typography sx={{ fontSize: "11.5px", color: theme.TEXT_SECONDARY }}>
            Deprecating keeps the registry row but drops every indexed point, so
            the model can no longer find the skill.
          </Typography>
        )}
      </Box>
    </Box>
  )
}

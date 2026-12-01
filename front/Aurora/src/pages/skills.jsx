import { useEffect, useMemo, useState } from "react"
import { useDispatch, useSelector } from "react-redux"
import {
  Alert,
  Box,
  Button,
  Chip,
  CircularProgress,
  InputAdornment,
  TextField,
  Typography,
} from "@mui/material"
import {
  Add as AddIcon,
  Bolt as BoltIcon,
  Layers as LayersIcon,
  Refresh as RefreshIcon,
  Search as SearchIcon,
  TextSnippet as TextSnippetIcon,
} from "@mui/icons-material"
import { useNavigate } from "react-router-dom"
import { useTheme } from "../hooks/use-theme"
import { BrowseSkillIndex, ReindexSkills } from "../redux/skillsSlice"

// One fieldset border colour, reused. MUI's TextField wants the fieldset
// targeted specifically, so a theme token alone does not reach it.
const textFieldStyle = (theme) => ({
  "& .MuiOutlinedInput-root": {
    "& fieldset": { borderColor: theme.BORDER_COLOR },
    "&:hover fieldset": { borderColor: theme.AURORA_PRIMARY },
    "&.Mui-focused fieldset": { borderColor: theme.AURORA_PRIMARY },
  },
})

function SkillCard({ skill }) {
  const { theme } = useTheme()
  const navigate = useNavigate()
  const [open, setOpen] = useState(false)
  const phrasings = skill.examples || []
  // A skill with no phrasings is reachable only by its own metadata text, so it
  // is far harder for the model to find. Say so rather than listing nothing.
  const thin = phrasings.length === 0

  return (
    <Box
      sx={{
        display: "flex",
        flexDirection: "column",
        gap: 1.2,
        p: 2,
        borderRadius: 2,
        bgcolor: theme.CHAT_BG,
        border: `1px solid ${theme.BORDER_COLOR}`,
        transition: "border-color 0.15s ease",
        "&:hover": { borderColor: `${theme.AURORA_PRIMARY}60` },
      }}
    >
      <Box sx={{ display: "flex", alignItems: "flex-start", gap: 1.2 }}>
        <Box
          sx={{
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            width: 32,
            height: 32,
            borderRadius: 1.5,
            flexShrink: 0,
            bgcolor: `${theme.AURORA_PRIMARY}18`,
            border: `1px solid ${theme.AURORA_PRIMARY}45`,
          }}
        >
          <BoltIcon sx={{ fontSize: 17, color: theme.AURORA_PRIMARY }} />
        </Box>

        <Box sx={{ flex: 1, minWidth: 0 }}>
          <Box sx={{ display: "flex", alignItems: "center", gap: 1, flexWrap: "wrap" }}>
            {/* skill_id, not name: the id is the identity the registry resolves
                and the model must send back. The name is a display label. */}
            <Typography
              sx={{ fontSize: "14px", fontWeight: 600, color: theme.TEXT_PRIMARY }}
            >
              {skill.name || skill.skill_id}
            </Typography>
            <Typography sx={{ fontSize: "11px", color: theme.TEXT_SECONDARY }}>
              {skill.skill_id}
            </Typography>
          </Box>
          {skill.description && (
            <Typography sx={{ fontSize: "12.5px", color: theme.TEXT_SECONDARY_CHAT, mt: 0.3 }}>
              {skill.description}
            </Typography>
          )}
        </Box>

        <Chip
          label={`${skill.point_count || 0} pts`}
          size="small"
          sx={{
            flexShrink: 0,
            bgcolor: `${theme.AURORA_ACCENT}18`,
            color: theme.AURORA_ACCENT,
            border: `1px solid ${theme.AURORA_ACCENT}45`,
            fontSize: "11px",
            fontWeight: 600,
          }}
        />
      </Box>

      {(skill.tags || []).length > 0 && (
        <Box sx={{ display: "flex", flexWrap: "wrap", gap: 0.6 }}>
          {skill.tags.map((tag) => (
            <Chip
              key={tag}
              label={tag}
              size="small"
              sx={{
                bgcolor: theme.SIDEBAR_HOVER,
                color: theme.TEXT_SECONDARY,
                border: `1px solid ${theme.BORDER_COLOR}`,
                fontSize: "11px",
              }}
            />
          ))}
        </Box>
      )}

      <Box sx={{ display: "flex", flexDirection: "column", gap: 0.6 }}>
        <Box sx={{ display: "flex", alignItems: "center", gap: 0.6 }}>
          <TextSnippetIcon sx={{ fontSize: 13, color: theme.TEXT_SECONDARY }} />
          <Typography
            sx={{
              fontSize: "11px",
              letterSpacing: "0.06em",
              textTransform: "uppercase",
              color: theme.TEXT_SECONDARY_CHAT,
              fontWeight: 600,
            }}
          >
            Retrieval phrasings
          </Typography>
        </Box>

        {thin ? (
          <Typography sx={{ fontSize: "12px", color: theme.RECORDING_RED }}>
            None indexed. This skill is reachable only by its own description, so
            the model will rarely find it — add phrasings.
          </Typography>
        ) : open ? (
          <Box sx={{ display: "flex", flexDirection: "column", gap: 0.4 }}>
            {phrasings.map((phrase) => (
              <Box
                key={phrase}
                sx={{
                  fontSize: "12px",
                  color: theme.TEXT_SECONDARY_CHAT,
                  px: 1,
                  py: 0.4,
                  borderRadius: 1,
                  bgcolor: theme.SIDEBAR_HOVER,
                }}
              >
                “{phrase}”
              </Box>
            ))}
          </Box>
        ) : (
          <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY_CHAT }}>
            “{phrasings[0]}”
            {phrasings.length > 1 && (
              <Box component="span" sx={{ color: theme.TEXT_SECONDARY }}>
                {" "}
                +{phrasings.length - 1} more
              </Box>
            )}
          </Typography>
        )}

        <Box sx={{ display: "flex", gap: 1, mt: 0.3 }}>
          {phrasings.length > 0 && (
            <Button
              size="small"
              onClick={() => setOpen((v) => !v)}
              sx={{
                color: theme.TEXT_SECONDARY,
                textTransform: "none",
                fontSize: "11.5px",
                minWidth: 0,
                px: 1,
                "&:hover": { bgcolor: theme.SIDEBAR_HOVER, color: theme.TEXT_PRIMARY },
              }}
            >
              {open ? "Show less" : `Show all ${phrasings.length}`}
            </Button>
          )}
          <Button
            size="small"
            onClick={() => navigate(`/skills/add?edit=${encodeURIComponent(skill.skill_id)}`)}
            sx={{
              color: theme.TEXT_SECONDARY,
              textTransform: "none",
              fontSize: "11.5px",
              minWidth: 0,
              px: 1,
              "&:hover": { bgcolor: theme.SIDEBAR_HOVER, color: theme.TEXT_PRIMARY },
            }}
          >
            Edit
          </Button>
        </Box>
      </Box>

      {skill.capability_text && (
        <Typography
          sx={{
            fontSize: "11.5px",
            color: theme.TEXT_SECONDARY,
            pt: 0.8,
            borderTop: `1px solid ${theme.BORDER_COLOR}`,
            wordBreak: "break-word",
          }}
        >
          <Box component="span" sx={{ fontWeight: 600 }}>
            Capability point:{" "}
          </Box>
          {skill.capability_text}
        </Typography>
      )}
    </Box>
  )
}

export default function Skills() {
  const { theme } = useTheme()
  const navigate = useNavigate()
  const dispatch = useDispatch()
  const { index, status, error, reindexing, reindexedPoints } = useSelector(
    (state) => state.skills
  )
  const [filter, setFilter] = useState("")

  useEffect(() => {
    dispatch(BrowseSkillIndex());
  }, [dispatch]);

  const loading = status === "loading"
  const skills = useMemo(() => {
    const all = index?.skills || []
    const needle = filter.trim().toLowerCase()
    if (!needle) return all
    // Search the phrasings too, not just the title. The phrasings are what the
    // model matches against, so "what time" finding current_time here is the
    // same judgement the retriever makes.
    return all.filter((s) =>
      [s.skill_id, s.name, s.description, ...(s.examples || [])]
        .filter(Boolean)
        .some((field) => field.toLowerCase().includes(needle))
    )
  }, [index, filter])

  const handleReindex = async () => {
    const points = await dispatch(ReindexSkills()).unwrap();
    // The rebuild replaces every point, so the previous view is stale either
    // way. Reload rather than patching a count we cannot trust.
    if (points >= 0) dispatch(BrowseSkillIndex());
  };

  return (
    <Box
      sx={{
        width: "80%",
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
      <Box
        sx={{
          display: "flex",
          alignItems: "center",
          justifyContent: "space-between",
          gap: 2,
          flexWrap: "wrap",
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
            Skill index
          </Typography>
          <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY, mt: 0.3 }}>
            What the model can retrieve, read from Qdrant itself.
          </Typography>
        </Box>

        <Box sx={{ display: "flex", gap: 1 }}>
          <Button
            variant="outlined"
            startIcon={reindexing ? <CircularProgress size={14} /> : <RefreshIcon />}
            disabled={reindexing || !index?.available}
            onClick={handleReindex}
            sx={{
              borderColor: theme.UPLOADER_BUTTON_BG,
              color: theme.UPLOADER_BUTTON_BG,
              textTransform: "none",
              "&:hover": { bgcolor: `${theme.UPLOADER_BUTTON_BG}22` },
            }}
          >
            Rebuild index
          </Button>
          <Button
            variant="contained"
            startIcon={<AddIcon />}
            onClick={() => navigate("/skills/add")}
            sx={{
              bgcolor: theme.AURORA_PRIMARY,
              color: "#fff",
              textTransform: "none",
              boxShadow: `0 0 15px ${theme.AURORA_PRIMARY}40`,
              "&:hover": { bgcolor: theme.AURORA_PRIMARY, opacity: 0.9 },
            }}
          >
            Add skill
          </Button>
        </Box>
      </Box>

      {error && <Alert severity="error">{error}</Alert>}

      {reindexedPoints !== null && (
        <Alert severity="success">
          Rebuilt {reindexedPoints} point{reindexedPoints === 1 ? "" : "s"}.
        </Alert>
      )}

      {loading && !index?.skills && (
        <Box sx={{ display: "flex", justifyContent: "center", py: 6 }}>
          <CircularProgress size={22} sx={{ color: theme.AURORA_PRIMARY }} />
        </Box>
      )}

      {/* The index being absent is a normal state, not an error: Qdrant may be
          down and discovery is running on the lexical fallback. Say which. */}
      {index && !index.available && (
        <Box
          sx={{
            display: "flex",
            flexDirection: "column",
            alignItems: "center",
            gap: 1.5,
            py: 6,
            borderRadius: 2,
            bgcolor: theme.CHAT_BG,
            border: `1px solid ${theme.BORDER_COLOR}`,
          }}
        >
          <LayersIcon sx={{ fontSize: 40, color: theme.TEXT_SECONDARY, opacity: 0.6 }} />
          <Typography sx={{ fontWeight: 600, fontSize: "15px", color: theme.TEXT_PRIMARY }}>
            Index unavailable
          </Typography>
          <Typography
            sx={{ fontSize: "13px", color: theme.TEXT_SECONDARY_CHAT, textAlign: "center", maxWidth: 460 }}
          >
            Qdrant is not reachable, so there is nothing to browse. Skills are
            still registered and discovery is falling back to keyword matching.
          </Typography>
        </Box>
      )}

      {index?.available && (
        <Box sx={{ display: "flex", gap: 2, flexWrap: "wrap", alignItems: "center" }}>
          <Chip
            icon={<LayersIcon />}
            label={`${index.collection || "collection"}`}
            size="small"
            sx={{
              bgcolor: theme.SIDEBAR_HOVER,
              color: theme.TEXT_SECONDARY,
              border: `1px solid ${theme.BORDER_COLOR}`,
              fontSize: "11.5px",
            }}
          />
          <Typography sx={{ fontSize: "12px", color: theme.TEXT_SECONDARY }}>
            {index.point_count} points · {index.skills.length} skills ·
            relevance floor {index.min_score ?? "n/a"}
          </Typography>
          <TextField
            size="small"
            placeholder="Filter by id, name or phrasing"
            value={filter}
            onChange={(e) => setFilter(e.target.value)}
            sx={{ ml: "auto", width: 280, ...textFieldStyle(theme) }}
            InputProps={{
              startAdornment: (
                <InputAdornment position="start">
                  <SearchIcon sx={{ fontSize: 17, color: theme.TEXT_SECONDARY }} />
                </InputAdornment>
              ),
              style: { color: theme.TEXT_PRIMARY },
            }}
          />
        </Box>
      )}

      {index?.available && skills.length === 0 && (
        <Typography sx={{ color: theme.TEXT_SECONDARY_CHAT, textAlign: "center", py: 6 }}>
          {filter
            ? `Nothing matches “${filter}”.`
            : "No skills are indexed yet. Add one to make it discoverable."}
        </Typography>
      )}

      {index?.available && skills.length > 0 && (
        <Box sx={{ display: "flex", flexDirection: "column", gap: 1.5 }}>
          {skills.map((skill) => (
            <SkillCard key={skill.skill_id} skill={skill} />
          ))}
        </Box>
      )}
    </Box>
  )
}

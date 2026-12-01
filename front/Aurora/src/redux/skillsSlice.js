import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const url = import.meta.env.VITE_BACK_END_URL;

const authHeaders = () => ({
  Authorization: localStorage.getItem("token") || "",
});

// The agent service answers with FastAPI's {"detail": ...} and the gateway can
// answer with {"error": ...}. Read whichever arrived rather than showing the
// user "Request failed" for a message the server already explained.
const messageOf = (err, fallback) =>
  err.response?.data?.detail || err.response?.data?.error || fallback;

// BrowseSkillIndex reads Qdrant, not Postgres. This is deliberately a different
// request from the list endpoint: the registry says what is installed, the
// index says what the model can actually find, and the two disagree whenever a
// rebuild failed or left something behind.
export const BrowseSkillIndex = createAsyncThunk(
  "skills/browseIndex",
  async (_, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${url}/api/v1/agent/skills/index`, {
        headers: authHeaders(),
      });
      return res.data;
    } catch (err) {
      return rejectWithValue(messageOf(err, "Could not read the skill index"));
    }
  }
);

export const RegisterSkill = createAsyncThunk(
  "skills/register",
  async (payload, { rejectWithValue }) => {
    try {
      const res = await axios.post(`${url}/api/v1/agent/skills`, payload, {
        headers: authHeaders(),
      });
      return res.data;
    } catch (err) {
      return rejectWithValue(messageOf(err, "Could not register the skill"));
    }
  }
);

export const DeprecateSkill = createAsyncThunk(
  "skills/deprecate",
  async (skillId, { rejectWithValue }) => {
    try {
      await axios.delete(`${url}/api/v1/agent/skills/${skillId}`, {
        headers: authHeaders(),
      });
      return skillId;
    } catch (err) {
      return rejectWithValue(messageOf(err, "Could not deprecate the skill"));
    }
  }
);

export const ReindexSkills = createAsyncThunk(
  "skills/reindex",
  async (_, { rejectWithValue }) => {
    try {
      const res = await axios.post(`${url}/api/v1/agent/skills/reindex`, null, {
        headers: authHeaders(),
      });
      return res.data?.points ?? 0;
    } catch (err) {
      return rejectWithValue(messageOf(err, "Could not rebuild the index"));
    }
  }
);

const skillsSlice = createSlice({
  name: "skills",
  initialState: {
    index: null,
    status: "idle",
    error: null,
    saving: false,
    savedSkillId: null,
    reindexing: false,
    reindexedPoints: null,
  },
  reducers: {
    clearSavedSkill(state) {
      state.savedSkillId = null;
    },
    clearError(state) {
      state.error = null;
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(BrowseSkillIndex.pending, (state) => {
        state.status = "loading";
        state.error = null;
      })
      .addCase(BrowseSkillIndex.fulfilled, (state, action) => {
        state.status = "succeeded";
        state.index = action.payload;
      })
      .addCase(BrowseSkillIndex.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.payload;
      })

      .addCase(RegisterSkill.pending, (state) => {
        state.saving = true;
        state.error = null;
        state.savedSkillId = null;
      })
      .addCase(RegisterSkill.fulfilled, (state, action) => {
        state.saving = false;
        state.savedSkillId = action.payload?.skill_id ?? null;
      })
      .addCase(RegisterSkill.rejected, (state, action) => {
        state.saving = false;
        state.error = action.payload;
      })

      .addCase(DeprecateSkill.pending, (state) => {
        state.error = null;
      })
      .addCase(DeprecateSkill.fulfilled, (state, action) => {
        // Deprecation is soft: the registry keeps the row. Drop it from the
        // browsed view so the page reflects what retrieval can still reach,
        // rather than pretending the skill was uninstalled.
        if (state.index?.skills) {
          state.index.skills = state.index.skills.filter(
            (s) => s.skill_id !== action.payload
          );
          state.index.point_count = state.index.skills.reduce(
            (n, s) => n + (s.point_count || 0),
            0
          );
        }
      })
      .addCase(DeprecateSkill.rejected, (state, action) => {
        state.error = action.payload;
      })

      .addCase(ReindexSkills.pending, (state) => {
        state.reindexing = true;
        state.error = null;
        state.reindexedPoints = null;
      })
      .addCase(ReindexSkills.fulfilled, (state, action) => {
        state.reindexing = false;
        state.reindexedPoints = action.payload;
      })
      .addCase(ReindexSkills.rejected, (state, action) => {
        state.reindexing = false;
        state.error = action.payload;
      });
  },
});

export const { clearSavedSkill, clearError } = skillsSlice.actions;

export default skillsSlice.reducer;

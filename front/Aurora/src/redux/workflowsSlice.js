import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";

const url = import.meta.env.VITE_BACK_END_URL;

const authHeaders = () => ({
  Authorization: localStorage.getItem("token") || "",
});

export const GetModels = createAsyncThunk(
  "workflows/fetchModels",
  async (_, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${url}/api/v1/agent/models`, { headers: authHeaders() });
      return { models: res.data?.models || [], default: res.data?.default || null };
    } catch (err) {
      return rejectWithValue(err.response?.data?.error || "Could not load models");
    }
  }
);

export const GetWorkflows = createAsyncThunk(
  "workflows/fetchWorkflows",
  async (_, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${url}/api/v1/agent/workflows`, { headers: authHeaders() });
      return res.data?.workflows || [];
    } catch (err) {
      return rejectWithValue(err.response?.data?.error || "Could not load workflows");
    }
  }
);

export const CreateWorkflow = createAsyncThunk(
  "workflows/createWorkflow",
  async ({ title } = {}, { rejectWithValue }) => {
    try {
      const res = await axios.post(`${url}/api/v1/agent/workflows`, { title }, {
        headers: authHeaders(),
      });
      return res.data;
    } catch (err) {
      return rejectWithValue(err.response?.data?.error || "Could not create workflow");
    }
  }
);

export const GetWorkflowTurns = createAsyncThunk(
  "workflows/fetchTurns",
  async ({ workflowId }, { rejectWithValue }) => {
    try {
      const res = await axios.get(`${url}/api/v1/agent/workflows/${workflowId}/turns`, {
        headers: authHeaders(),
      });
      return { workflowId, turns: res.data?.turns || [] };
    } catch (err) {
      return rejectWithValue(err.response?.data?.error || "Could not load turns");
    }
  }
);

export const DeleteWorkflow = createAsyncThunk(
  "workflows/deleteWorkflow",
  async ({ workflowId }, { rejectWithValue }) => {
    try {
      await axios.delete(`${url}/api/v1/agent/workflows/${workflowId}`, { headers: authHeaders() });
      return workflowId;
    } catch (err) {
      return rejectWithValue(err.response?.data?.error || "Could not delete workflow");
    }
  }
);

// The breakdown of a run: every model call, every tool call, every result that
// was written to the store. Keyed by workflow, so moving between breakdowns does
// not refetch one that is already loaded.
export const GetWorkflowTrace = createAsyncThunk(
  "workflows/fetchTrace",
  async ({ workflowId, force = false }, { getState, rejectWithValue }) => {
    const cached = getState().workflows.trace[workflowId];
    if (cached && !force) return { workflowId, trace: cached };
    try {
      const res = await axios.get(`${url}/api/v1/agent/workflows/${workflowId}/trace`, {
        headers: authHeaders(),
      });
      return { workflowId, trace: res.data };
    } catch (err) {
      return rejectWithValue({
        workflowId,
        message: err.response?.data?.error || "Could not load the trace",
      });
    }
  }
);

// Read one stored result back. Results are temporary, so an expired one is a
// normal answer here rather than a failure: the trace row outlives the payload.
export const GetWorkflowResult = createAsyncThunk(
  "workflows/fetchResult",
  async ({ workflowId, resultId }, { rejectWithValue }) => {
    try {
      const res = await axios.get(
        `${url}/api/v1/agent/workflows/${workflowId}/results/${resultId}`,
        { headers: authHeaders() }
      );
      return { workflowId, resultId, result: res.data };
    } catch (err) {
      return rejectWithValue({
        workflowId,
        resultId,
        message: err.response?.data?.error || "Could not read that result",
      });
    }
  }
);

const workflowsSlice = createSlice({
  name: "workflows",
  initialState: {
    list: [],
    turns: {},
    // Trace per workflow id: { workflowId: { workflowId, title, events, summary } }
    trace: {},
    traceStatus: {},
    // A stored result the reader opened, keyed by result id.
    results: {},
    resultsStatus: {},
    models: [],
    defaultModel: null,
    streaming: false,
    delta: "",
    skillsUsed: [],
    status: "idle",
    error: null,
  },
  reducers: {
    // The workflow id is carried so a cached trace can be dropped: a new run
    // appends to it, and a breakdown left open must not keep showing the
    // previous run's steps.
    streamStarted(state, action) {
      state.streaming = true;
      state.delta = "";
      state.skillsUsed = [];
      state.error = null;
      if (action?.payload?.workflowId) delete state.trace[action.payload.workflowId];
    },
    streamAppended(state, action) {
      state.delta += action.payload.token;
    },
    streamSkill(state, action) {
      if (!state.skillsUsed.includes(action.payload.name)) {
        state.skillsUsed.push(action.payload.name);
      }
    },
    streamDone(state, action) {
      state.streaming = false;
      const { workflowId, content, skillsUsed } = action.payload;
      const turn = {
        id: `stream-${Date.now()}`,
        role: "assistant",
        content: content || "",
        skills: skillsUsed || [],
        createdAt: new Date().toISOString(),
      };
      state.turns[workflowId] = [...(state.turns[workflowId] || []), turn];
      state.delta = "";
      state.skillsUsed = [];
    },
    streamErrored(state, action) {
      state.streaming = false;
      state.error = action.payload;
      state.delta = "";
      state.skillsUsed = [];
    },
    userTurnAdded(state, action) {
      const { workflowId, turn } = action.payload;
      state.turns[workflowId] = [...(state.turns[workflowId] || []), turn];
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(GetModels.fulfilled, (state, action) => {
        state.models = action.payload.models;
        state.defaultModel = action.payload.default;
      })
      .addCase(GetWorkflows.fulfilled, (state, action) => {
        state.list = action.payload;
      })
      .addCase(CreateWorkflow.fulfilled, (state, action) => {
        state.list = [action.payload, ...state.list];
      })
      .addCase(GetWorkflowTurns.fulfilled, (state, action) => {
        state.turns[action.payload.workflowId] = action.payload.turns;
      })
      .addCase(GetWorkflowTrace.pending, (state, action) => {
        state.traceStatus[action.meta.arg.workflowId] = "loading";
      })
      .addCase(GetWorkflowTrace.fulfilled, (state, action) => {
        const { workflowId, trace } = action.payload;
        state.trace[workflowId] = trace;
        state.traceStatus[workflowId] = "ready";
      })
      .addCase(GetWorkflowTrace.rejected, (state, action) => {
        state.traceStatus[action.meta.arg.workflowId] = "failed";
        state.error = action.payload?.message || "Could not load the trace";
      })
      .addCase(GetWorkflowResult.pending, (state, action) => {
        state.resultsStatus[action.meta.arg.resultId] = "loading";
      })
      .addCase(GetWorkflowResult.fulfilled, (state, action) => {
        const { resultId, result } = action.payload;
        state.results[resultId] = result;
        state.resultsStatus[resultId] = "ready";
      })
      .addCase(GetWorkflowResult.rejected, (state, action) => {
        state.resultsStatus[action.meta.arg.resultId] = "failed";
      })
      .addCase(DeleteWorkflow.fulfilled, (state, action) => {
        state.list = state.list.filter((wf) => wf.workflowId !== action.payload);
        delete state.turns[action.payload];
        delete state.trace[action.payload];
        delete state.traceStatus[action.payload];
      })
      .addCase(DeleteWorkflow.rejected, (state, action) => {
        state.error = action.payload;
      });
  },
});

export const {
  streamStarted,
  streamAppended,
  streamSkill,
  streamDone,
  streamErrored,
  userTurnAdded,
} = workflowsSlice.actions;

export default workflowsSlice.reducer;
import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "axios";
const url = import.meta.env.VITE_BACK_END_URL;

export const GetMessages = createAsyncThunk(
  "Messages/fetchMessageOfGivenChat",
  async ({ conversationId }, { rejectWithValue }) => {
    try {
      const token = localStorage.getItem("token"); // get your JWT
      if (!token) return rejectWithValue("Unauthorized: No token found");
      if (!conversationId) return rejectWithValue("Unauthorized: No conversationId found");
      const res = await axios.get(`${url}/api/v1/conversations/${conversationId}/messages`, {
        headers: {
          Authorization: `${token}`,
        },
      });

      if (res.status != 200) {
        console.log("Something went wrong");
        return rejectWithValue("Something went wrong");
      }


      var result = res.data

      return { Messages: result.messages || [], conversationId: conversationId };
    } catch (err) {
      console.log(err.data.error);
      return rejectWithValue("Something went wrong");
    }
  }
);


export const SendTextMessage = createAsyncThunk(
  "Messages/fetchSendMessagesOfGivenChat",
  async ({ conversationId, Textmessage }, { rejectWithValue }) => {

    try {
      const token = localStorage.getItem("token"); // get your JWT
      if (!token) return rejectWithValue("Unauthorized: No token found");
      const res = await axios.post(`${url}/api/v1/conversations/${conversationId}/messages`, {
        text: Textmessage,
      }, {
        headers: {
          'Authorization': `${token}`,
          'Content-Type': 'application/json',
        }
      });


      var result = res.data
      return { Message: result, conversationId: conversationId };
    } catch (err) {
      console.log(err);
      return rejectWithValue("Something went wrong");
    }
  }
);


function PushMessage({ Data, conversationId, Message }) {
  Data[conversationId] = [...(Data[conversationId] || []), Message]
  console.log("PushMessage  : ", Data, conversationId, Message, Data[conversationId])
  return Data
}

function PushMessages({ Data, conversationId, Messages }) {
  Data[conversationId] = [...(Data[conversationId] || []), ...Messages]
  return Data
}

function SetMessages({ Data, conversationId, Messages }) {
  Data[conversationId] = (Messages || [])
  return Data
}



const MessagesSlice = createSlice({
  name: "Messages",
  initialState: {
    data: {},
    pending: {},
    status: "idle",
    error: null,
  },
  reducers: {},
  extraReducers: (builder) => {
    builder
      .addCase(GetMessages.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.payload;
      })
      .addCase(GetMessages.pending, (state) => {
        state.status = "loading";
        state.error = null;
      })
      .addCase(SendTextMessage.pending, (state) => {
        state.status = "loading";
        state.error = null;
      })
      .addCase(GetMessages.fulfilled, (state, action) => {
        state.data = SetMessages({ Data: state.data, ...action.payload })
        state.pending[action.payload.conversationId] = false
        return
      })
      .addCase(SendTextMessage.fulfilled, (state, action) => {
        state.data = PushMessage({ Data: state.data, ...action.payload })
        state.pending[action.payload.conversationId] = true
        return
      })
      .addCase(SendTextMessage.rejected, (state, action) => {
        state.status = "failed";
        state.error = action.payload;
      })
      .addCase("ADD_MESSAGE", (state, action) => {
        const { conversationId, message } = action.payload;
        state.data = PushMessage({ Data: state.data, conversationId, Message: message });
        state.pending[conversationId] = false;
      })
  },
});

export default MessagesSlice.reducer;


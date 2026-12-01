import { createSlice, createAsyncThunk } from "@reduxjs/toolkit";
import axios from "../utils/api";
import { jwtDecode } from "jwt-decode"; // Corrected import, it's a default export

const url = import.meta.env.VITE_BACK_END_URL;

// Utility function to check if the token is expired
export function isTokenExpired(token) {
  if (!token) return true;

  const decodedToken = jwtDecode(token);
  const currentTime = Date.now() / 1000; // in seconds

  return decodedToken.exp < currentTime; // true if expired
}

// Async thunks
export const login = createAsyncThunk(
  "auth/login",
  async ({ email, password }, { rejectWithValue }) => {
    try {
      const res = await axios.post(`${url}/api/auth/login`, { email, password });
      const token = res.data.token;
      const refreshToken = res.data.refreshToken;
      const decodedToken = jwtDecode(token);
      let user = decodedToken.User;

      localStorage.setItem("token", token);
      if (refreshToken) localStorage.setItem("refreshToken", refreshToken);
      localStorage.setItem("user", JSON.stringify(user));

      return { user, token };
    } catch (err) {
      return rejectWithValue(
        err.response?.data?.message ||
          err.response?.data?.error ||
          "Something went wrong"
      );
    }
  }
);

export const signup = createAsyncThunk(
  "auth/signup",
  async ({ Email, Password, Name, TypeID }, { rejectWithValue }) => {
    try {
      await axios.post(`${url}/api/auth/register`, {
        email: Email,
        password: Password,
        name: Name,
      });

      const res = await axios.post(`${url}/api/auth/login`, {
        email: Email,
        password: Password,
      });
      const token = res.data.token;
      const refreshToken = res.data.refreshToken;
      const decodedToken = jwtDecode(token);
      let user = decodedToken.User;

      if (!user) {
        return rejectWithValue(
          "Registration succeeded but the session could not be created"
        );
      }

      localStorage.setItem("token", token);
      if (refreshToken) localStorage.setItem("refreshToken", refreshToken);
      localStorage.setItem("user", JSON.stringify(user));

      return { user, token };
    } catch (err) {
      return rejectWithValue(
        err.response?.data?.error ||
          err.response?.data?.message ||
          "Something went wrong"
      );
    }
  }
);

// refreshSession re-fetches the profile (voice, provider, name) from the
// gateway so a stored token keeps the user record up to date without a
// re-login. On 401 it hands over to logout handling upstream.
export const refreshSession = createAsyncThunk(
  "auth/refreshSession",
  async (_, { getState, rejectWithValue }) => {
    const { accessToken } = getState().auth;
    if (!accessToken) return rejectWithValue("no token");

    try {
      const res = await axios.get(`${url}/api/auth/me`,
        localStorage.getItem("token")
          ? { headers: { Authorization: localStorage.getItem("token") } }
          : undefined
      );
      const user = {
        ...res.data,
        UserID: res.data.UserID,
      };
      localStorage.setItem("user", JSON.stringify(user));
      return user;
    } catch (err) {
      return rejectWithValue(
        err.response?.data?.error || "Could not refresh the session"
      );
    }
  }
);

const authSlice = createSlice({
  name: "auth",
  initialState: {
    user: JSON.parse(localStorage.getItem("user")) || null,
    accessToken: localStorage.getItem("token") || null,
    isAuthenticated: !!localStorage.getItem("token"),
    error: null,
    authStatus: "idle",
  },
  reducers: {
    logout: (state) => {
      state.user = null;
      state.accessToken = null;
      state.isAuthenticated = false;
      state.error = null;

      localStorage.removeItem("token");
      localStorage.removeItem("refreshToken");
      localStorage.removeItem("user");
    },
    autoLogout: (state) => {
      state.isAuthenticated = false;
      state.accessToken = null;
      state.user = null;
      state.error = "Session expired, please log in again";

      localStorage.removeItem("token");
      localStorage.removeItem("refreshToken");
      localStorage.removeItem("user");
    },
  },
  extraReducers: (builder) => {
    builder
      .addCase(login.pending, (state) => {
        state.authStatus = "loading";
      })
      .addCase(login.fulfilled, (state, action) => {
        state.authStatus = "succeeded";
        state.user = action.payload.user;
        state.accessToken = action.payload.token;
        state.isAuthenticated = true;
        state.error = null;
      })
      .addCase(login.rejected, (state, action) => {
        state.authStatus = "failed";
        state.error = action.payload;
      })
      .addCase(signup.pending, (state) => {
        state.authStatus = "loading";
      })
      .addCase(signup.fulfilled, (state, action) => {
        state.authStatus = "succeeded";
        state.user = action.payload.user;
        state.accessToken = action.payload.token;
        state.isAuthenticated = true;
        state.error = null;
      })
      .addCase(signup.rejected, (state, action) => {
        state.authStatus = "failed";
        state.error = action.payload;
      })
      .addCase(refreshSession.pending, (state) => {
        state.authStatus = "loading";
      })
      .addCase(refreshSession.fulfilled, (state, action) => {
        state.authStatus = "succeeded";
        state.user = action.payload;
        state.error = null;
      })
      .addCase(refreshSession.rejected, (state, action) => {
        state.error = action.payload;
      });
  },
});

export const { logout, autoLogout } = authSlice.actions;
export default authSlice.reducer;

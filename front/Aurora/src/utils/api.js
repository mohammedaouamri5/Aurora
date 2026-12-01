import axios from "axios";

const url = import.meta.env.VITE_BACK_END_URL;

export const getAccessToken = () => localStorage.getItem("token");
export const getRefreshToken = () => localStorage.getItem("refreshToken");

export function persistTokens({ token, refreshToken } = {}) {
  if (token) localStorage.setItem("token", token);
  if (refreshToken) localStorage.setItem("refreshToken", refreshToken);
}

export function clearAuthStorage() {
  localStorage.removeItem("token");
  localStorage.removeItem("refreshToken");
  localStorage.removeItem("user");
}

let refreshing = null;

// refreshAccessToken exchanges the stored refresh token for a fresh access +
// refresh pair. Concurrent 401s share a single in-flight request.
async function refreshAccessToken() {
  const refreshToken = getRefreshToken();
  if (!refreshToken) return null;
  if (!refreshing) {
    refreshing = axios
      .post(`${url}/api/auth/refresh`, { refreshToken })
      .then((res) => {
        persistTokens(res.data);
        return res.data.token;
      })
      .catch(() => null)
      .finally(() => {
        refreshing = null;
      });
  }
  return refreshing;
}

axios.interceptors.request.use((config) => {
  const token = getAccessToken();
  if (token) {
    config.headers = config.headers || {};
    config.headers.Authorization = token;
  }
  return config;
});

axios.interceptors.response.use(
  (res) => res,
  async (error) => {
    const { config, response } = error;
    const isRefreshCall = config?.url?.includes("/api/auth/refresh");
    if (response?.status === 401 && config && !config._retry && !isRefreshCall) {
      config._retry = true;
      const newToken = await refreshAccessToken();
      if (newToken) {
        config.headers = config.headers || {};
        config.headers.Authorization = newToken;
        return axios(config);
      }
      clearAuthStorage();
      if (window.location.pathname !== "/login") {
        window.location.href = "/login";
      }
    }
    return Promise.reject(error);
  }
);

export default axios;
const url = import.meta.env.VITE_BACK_END_URL_WSS;

const wsURL = (path, query = {}) => {
  const token = localStorage.getItem("token");
  const params = new URLSearchParams(query);
  if (token) params.set("token", token);
  return `${url}${path}?${params.toString()}`;
};

export const connectToMessagesWS = () => ({
  type: 'WSM_CONNECT',
  payload: { url: wsURL('/ws', { channel: 'messages' }) }, // use your Go server's WSS endpoint
});

export const connectToTitlesWS = () => ({
  type: 'WST_CONNECT',
  payload: { url: wsURL('/ws', { channel: 'titles' }) }, // use your Go server's WSS endpoint
});


export const sendWSMessage = (payload) => ({
  type: 'WSM_SEND',
  payload,
});
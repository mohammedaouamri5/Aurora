
let WSM = null;
let WSMUrl = null;
let WSMReconnectTimer = null;
let WSMReconnectAttempt = 0;
let WSMManualClose = false;

const WSM_MAX_RECONNECT_BACKOFF = 30000;

let WST = null;
let WSTUrl = null;
let WSTReconnectTimer = null;
let WSTReconnectAttempt = 0;
let WSTManualClose = false;

const WST_MAX_RECONNECT_BACKOFF = 30000;

function scheduleWSTReconnect(store) {
  if (WSTManualClose || WSTReconnectTimer !== null) {
    return;
  }
  const delay = Math.min(1500 * Math.pow(2, WSTReconnectAttempt), WST_MAX_RECONNECT_BACKOFF);
  WSTReconnectAttempt += 1;
  WSTReconnectTimer = setTimeout(() => {
    WSTReconnectTimer = null;
    store.dispatch({ type: 'WST_CONNECT' });
  }, delay);
}

function scheduleWSMReconnect(store) {
  if (WSMManualClose || WSMReconnectTimer !== null) {
    return;
  }
  const delay = Math.min(1500 * Math.pow(2, WSMReconnectAttempt), WSM_MAX_RECONNECT_BACKOFF);
  WSMReconnectAttempt += 1;
  WSMReconnectTimer = setTimeout(() => {
    WSMReconnectTimer = null;
    store.dispatch({ type: 'WSM_CONNECT' });
  }, delay);
}

import { GetConversations } from "./ConversationaNameSlice";
import { GetMessages } from "./MessegesSlice";

export const websocketMessages = store => next => action => {

  console.log("action type:", action.type);
  switch (action.type) {
    case 'WSM_CONNECT':
      if (WSM !== null) {
        break;
      }

      WSMUrl = action.payload?.url ?? WSMUrl;
      if (!WSMUrl) {
        break;
      }

      WSM = new WebSocket(WSMUrl);

      WSM.onopen = () => {
        const wasReconnect = WSMReconnectAttempt > 0;
        WSMReconnectAttempt = 0;
        store.dispatch({ type: 'WSM_CONNECTED' });
        if (wasReconnect) {
          backfill(store);
        }
      };

      WSM.onmessage = event => {
        console.log(event.data)
        const data = JSON.parse(event.data);
        store.dispatch({ type: 'ADD_MESSAGE', Messages: store.getState().Messages, payload: data });
      };

      WSM.onclose = () => {
        WSM = null;
        store.dispatch({ type: 'WSM_DISCONNECTED' });
        scheduleWSMReconnect(store);
      };

      WSM.onerror = (error) => {
        console.error('WebSocket error:', error);
        store.dispatch({ type: 'WSM_ERROR', payload: 'WebSocket connection error' });
      };

      break;

    case 'WSM_DISCONNECT':
      // Clean shutdown (e.g. logout): stop all reconnection timers.
      WSMManualClose = true;
      if (WSM) {
        WSM.close();
        WSM = null;
      }
      break;

    case 'WSM_SEND':
      if (WSM && WSM.readyState === WebSocket.OPEN) {
        WSM.send(JSON.stringify(action.payload));
      }
      break;

    default:
      break;
  }

  return next(action);
};



export const websocketTitle = store => next => action => {

  console.log("action type:", action.type);
  switch (action.type) {
    case 'WST_CONNECT':
      if (WST !== null) {
        break;
      }

      WSTUrl = action.payload?.url ?? WSTUrl;
      if (!WSTUrl) {
        break;
      }

      WST = new WebSocket(WSTUrl);

      WST.onopen = () => {
        WSTReconnectAttempt = 0;
        store.dispatch({ type: 'WST_CONNECTED' });
      };

      
      WST.onmessage = event => {
        console.log(event.data)
        const data = JSON.parse(event.data);

        store.dispatch({ type: 'UPDATE_TITLE',  payload: data , state : store.getState()});
      };

      WST.onclose = () => {
        WST = null;
        store.dispatch({ type: 'WST_DISCONNECTED' });
        scheduleWSTReconnect(store);
      };

      WST.onerror = (error) => {
        console.error('WebSocket error:', error);
        store.dispatch({ type: 'WST_ERROR', payload: 'WebSocket connection error' });
      };

      break;

    case 'WST_DISCONNECT':
      // Clean shutdown (e.g. logout): stop all reconnection timers.
      WSTManualClose = true;
      if (WST) {
        WST.close();
        WST = null;
      }
      break;

    case 'WST_SEND':
      if (WST && WST.readyState === WebSocket.OPEN) {
        WST.send(JSON.stringify(action.payload));
      }
      break;

    default:
      break;
  }

  return next(action);
};

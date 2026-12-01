import { configureStore } from "@reduxjs/toolkit";
import authReducer from "./authSlice.js";
import ConversationsNameReducer from "./ConversationaNameSlice.js";
import MyDocsReducer from "./my-docs.js";
import MessagesReducer from "./MessegesSlice";
import WorkflowsReducer from "./workflowsSlice.js";
import SkillsReducer from "./skillsSlice.js";
import { websocketMessages, websocketTitle } from "./websocketMiddleware.js";
import { websocketMessageReducer, websocketTitleReducer } from "./websocketReducer.js";

const store = configureStore({
  reducer: {
    Messages: MessagesReducer,
    auth: authReducer,
    ConversationsName: ConversationsNameReducer,
    MyDocs: MyDocsReducer,
    workflows: WorkflowsReducer,
    skills: SkillsReducer,
    websocketMessages: websocketMessageReducer,
    websocketTitles: websocketTitleReducer,
  },
  middleware: (getDefaultMiddleware) => getDefaultMiddleware().concat(websocketMessages).concat(websocketTitle),
});

export default store;
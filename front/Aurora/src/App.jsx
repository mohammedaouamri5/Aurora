import { useEffect } from "react";
import Conversation from "./pages/conversation";
import RAG from "./pages/rag";
import Settings from "./pages/settings";
import Agent from "./pages/agent";
import WorkflowTrace from "./pages/workflow-trace";
import Skills from "./pages/skills";
import SkillAdd from "./pages/skill-add";
import { connectToMessagesWS, connectToTitlesWS } from "./redux/wsActions";
import { Routes, Route, Navigate } from "react-router-dom";
import { useDispatch, useSelector } from "react-redux";
import { ThemeProvider } from "./hooks/use-theme.jsx";
import { autoLogout, isTokenExpired, refreshSession } from "./redux/authSlice";
import PortectedRoutes from "./utils/PortectedRoutes";
import Login from "./components/auth/Login";
import Signup from "./components/auth/Signup";
import { AppLayout } from "./components/layout/AppLayout";

function App() {
  const dispatch = useDispatch();

  const websocketMessagesconnected = useSelector(
    (state) => state.websocketMessages.connected
  );
  const websocketTitlesconnected = useSelector(
    (state) => state.websocketTitles.connected
  );

  const { accessToken } = useSelector((state) => state.auth);

  useEffect(() => {
    if (accessToken && !websocketMessagesconnected) {
      dispatch(connectToMessagesWS());
    }
  }, [dispatch, websocketMessagesconnected, accessToken]);

  useEffect(() => {
    if (accessToken && !websocketTitlesconnected) {
      dispatch(connectToTitlesWS());
    }
  }, [dispatch, websocketTitlesconnected, accessToken]);

  useEffect(() => {
    if (accessToken) {
      const isExpired = isTokenExpired(accessToken);
      if (isExpired) {
        dispatch(autoLogout());
      }
    } else {
      dispatch(autoLogout());
    }
  }, [dispatch, accessToken]);

  // Keep the stored profile (notably voice/provider) in sync with the DB.
  useEffect(() => {
    if (accessToken) dispatch(refreshSession());
  }, [dispatch, accessToken]);

  return (
    <ThemeProvider>
      <Routes>
        {/* Public routes */}
        <Route path="/login" element={<Login />} />
        <Route path="/signup" element={<Signup />} />
        <Route path="/" element={<Navigate to="/conversation" replace />} />

        {/* Protected routes with shared layout */}
        <Route element={<PortectedRoutes />}>
          <Route element={<AppLayout />}>
            <Route path="/conversation" element={<Conversation />} />
            <Route path="/rag" element={<RAG />} />
            <Route path="/settings" element={<Settings />} />
            <Route path="/agent" element={<Agent />} />
            {/* The breakdown of one run: everything the agent did, in order.
                Nested under /agent so the studio stays the entry point and the
                back button has somewhere to return to. */}
            <Route path="/agent/:workflowId/trace" element={<WorkflowTrace />} />
            <Route path="/skills" element={<Skills />} />
            <Route path="/skills/add" element={<SkillAdd />} />
          </Route>
        </Route>
      </Routes>
    </ThemeProvider>
  );
}

export default App;

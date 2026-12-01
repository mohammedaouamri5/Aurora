import { Navigate, Outlet } from "react-router-dom";
import { useSelector } from "react-redux";

const PortectedRoutes = () => {
  const { isAuthenticated } = useSelector((state) => state.auth);

  if (!isAuthenticated) {
    return <Navigate to="/login" />;
  }

  return <Outlet />;
};

export default PortectedRoutes;
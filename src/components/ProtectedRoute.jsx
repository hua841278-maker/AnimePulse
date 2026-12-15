import { Navigate, Outlet } from 'react-router-dom';
import { useAuth } from '../context/AuthContext';

const ProtectedRoute = () => {
  const { user, loading } = useAuth();
  
  // Wait for auth context to load before making a decision
  if (loading) {
    return <div style={{ padding: '4rem', textAlign: 'center' }}>验证身份中...</div>;
  }

  // Check if JWT token exists and is valid
  const token = localStorage.getItem('admin_token');
  if (!user || !token) {
    return <Navigate to="/admin/login" replace />;
  }

  // Verify token hasn't expired (client-side check)
  try {
    const base64Url = token.split('.')[1];
    const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/');
    const payload = JSON.parse(atob(base64));
    if (payload.exp && payload.exp * 1000 < Date.now()) {
      // Token expired — force re-login
      localStorage.removeItem('admin_user');
      localStorage.removeItem('admin_token');
      return <Navigate to="/admin/login" replace />;
    }
  } catch {
    return <Navigate to="/admin/login" replace />;
  }

  return <Outlet />;
};

export default ProtectedRoute;

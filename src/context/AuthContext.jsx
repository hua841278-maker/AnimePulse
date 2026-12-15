import { createContext, useState, useEffect, useContext, useCallback } from 'react';
import { API_BASE } from '../config';

const AuthContext = createContext();

export const AuthProvider = ({ children }) => {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);
  
  useEffect(() => {
    const savedUser = localStorage.getItem('admin_user');
    const savedToken = localStorage.getItem('admin_token');
    if (savedUser && savedToken) {
      // Validate token expiry (JWT payload is base64url encoded)
      try {
        const base64Url = savedToken.split('.')[1];
        const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/');
        const payload = JSON.parse(atob(base64));
        if (payload.exp && payload.exp * 1000 > Date.now()) {
          setUser(JSON.parse(savedUser));
        } else {
          // Token expired — clear
          localStorage.removeItem('admin_user');
          localStorage.removeItem('admin_token');
        }
      } catch {
        localStorage.removeItem('admin_user');
        localStorage.removeItem('admin_token');
      }
    }
    setLoading(false);
  }, []);

  const login = async (googleCredential) => {
    /**
     * Admin login flow:
     * 1. Send Google credential to backend /api/admin/login
     * 2. Backend verifies Google token + checks email whitelist
     * 3. Backend returns JWT token
     * 4. Store JWT for all subsequent admin API calls
     */
    try {
      const response = await fetch(`${API_BASE}/api/admin/login`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: googleCredential })
      });

      const data = await response.json();

      if (!response.ok) {
        return { success: false, message: data.detail || '登录失败' };
      }

      if (data.success) {
        setUser(data.user);
        localStorage.setItem('admin_user', JSON.stringify(data.user));
        localStorage.setItem('admin_token', data.token);
        return { success: true };
      } else {
        return { success: false, message: data.message || '登录失败' };
      }
    } catch (error) {
      console.error("Admin login error:", error);
      return { success: false, message: '网络请求失败，请重试' };
    }
  };

  const logout = () => {
    setUser(null);
    localStorage.removeItem('admin_user');
    localStorage.removeItem('admin_token');
  };

  /**
   * Returns auth headers for admin API requests.
   * All admin API calls should include these headers.
   */
  const getAuthHeaders = useCallback(() => {
    const token = localStorage.getItem('admin_token');
    if (!token) return {};
    return { 'Authorization': `Bearer ${token}` };
  }, []);

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, getAuthHeaders }}>
      {children}
    </AuthContext.Provider>
  );
};

export const useAuth = () => useContext(AuthContext);

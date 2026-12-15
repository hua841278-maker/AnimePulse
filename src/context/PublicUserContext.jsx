import { createContext, useState, useEffect, useContext, useCallback } from 'react';
import { API_BASE } from '../config';

const PublicUserContext = createContext();

export const PublicUserProvider = ({ children }) => {
  const [publicUser, setPublicUser] = useState(null);
  
  useEffect(() => {
    const savedUserStr = localStorage.getItem('public_user');
    if (savedUserStr) {
      try {
        const savedUser = JSON.parse(savedUserStr);
        const token = savedUser?.session_token;
        if (token) {
          const base64Url = token.split('.')[1];
          const base64 = base64Url.replace(/-/g, '+').replace(/_/g, '/');
          const payload = JSON.parse(atob(base64));
          if (payload.exp && payload.exp * 1000 > Date.now()) {
            setPublicUser(savedUser);
            return;
          }
        }
      } catch (err) {
        console.error("Failed to parse or validate public user token:", err);
      }
      // Clear expired or invalid public user session
      localStorage.removeItem('public_user');
    }
  }, []);

  const loginPublicUser = async (credentialResponse) => {
    try {
      const response = await fetch(`${API_BASE}/api/auth/google`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ token: credentialResponse.credential })
      });
      
      const data = await response.json();
      if (data.success) {
        setPublicUser(data.user);
        localStorage.setItem('public_user', JSON.stringify(data.user));
        return true;
      }
      // Return error detail from server
      const errMsg = data.detail || data.message || 'Login failed';
      console.error('[PublicUserContext] login rejected:', errMsg);
      return false;
    } catch (error) {
      console.error("Public login error:", error);
      return false;
    }
  };

  const logoutPublicUser = () => {
    setPublicUser(null);
    localStorage.removeItem('public_user');
  };

  /**
   * Returns the Authorization header object using the server-issued session_token.
   * Use this in fetch() calls that require authentication (comments, likes).
   * Example: fetch(url, { headers: { ...getAuthHeader(), 'Content-Type': 'application/json' } })
   */
  const getAuthHeader = useCallback(() => {
    if (!publicUser?.session_token) return {};
    return { 'Authorization': `Bearer ${publicUser.session_token}` };
  }, [publicUser?.session_token]);

  return (
    <PublicUserContext.Provider value={{ publicUser, loginPublicUser, logoutPublicUser, getAuthHeader }}>
      {children}
    </PublicUserContext.Provider>
  );
};

export const usePublicUser = () => useContext(PublicUserContext);

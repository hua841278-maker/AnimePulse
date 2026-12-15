import { useNavigate, Link } from 'react-router-dom';
import { useAuth } from '../../context/AuthContext';
import { useState } from 'react';
import Logo from '../../components/Logo';
import LazyGoogleLogin from '../../components/LazyGoogleLogin';
import './Login.css';

const Login = () => {
  const navigate = useNavigate();
  const { login } = useAuth();
  const [error, setError] = useState('');
  const [loading, setLoading] = useState(false);

  const onSuccess = async (credentialResponse) => {
    setError('');
    setLoading(true);
    
    const result = await login(credentialResponse.credential);
    
    if (result.success) {
      navigate('/admin', { replace: true });
    } else {
      setError(result.message || '登录失败，请确认您有管理员权限。');
    }
    setLoading(false);
  };

  const onError = () => {
    setError('Google 登录失败，请重试。');
  };

  return (
    <div className="login-container">
      <div className="login-box">
        <Logo width="64px" height="64px" className="login-logo" />
        <h2>AnimePulse Admin</h2>
        <p>管理后台 · 仅限授权管理员</p>
        <div className="login-divider"></div>
        
        {error && (
          <div className="login-error">
            ⚠️ {error}
          </div>
        )}
        
        {loading ? (
          <p className="login-loading">身份验证中</p>
        ) : (
          <div className="google-btn-wrapper">
            <LazyGoogleLogin
              onSuccess={onSuccess}
              onError={onError}
              buttonLabel="Sign in with Google"
              loadingLabel="Loading Google..."
              useOneTap
              theme="filled_black"
              shape="pill"
              size="large"
            />
          </div>
        )}

        <div className="security-badge">
          🔒 SSL 加密 · Google OAuth 2.0 认证
        </div>

        <div className="login-footer">
          <p>
            <Link to="/">← 返回网站首页</Link>
          </p>
        </div>
      </div>
    </div>
  );
};

export default Login;

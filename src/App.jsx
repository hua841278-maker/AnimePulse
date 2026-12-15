import { Suspense, lazy, useEffect } from 'react'
import { Routes, Route, Outlet, Navigate, useParams, useLocation } from 'react-router-dom'
import { useLang } from './context/LanguageContext'
import { API_BASE } from './config'
import { useDelayedMascot } from './hooks/useDelayedMascot'
import Navbar from './components/Navbar'
import Footer from './components/Footer'
import ProtectedRoute from './components/ProtectedRoute'
import AdminLayout from './components/AdminLayout'
import './App.css'

// ── Lazy Loaded Pages ──
const Home = lazy(() => import('./pages/Home'))
const Post = lazy(() => import('./pages/Post'))
const Anime = lazy(() => import('./pages/Anime'))
const Search = lazy(() => import('./pages/Search'))
const CategoryPage = lazy(() => import('./pages/CategoryPage'))
const About = lazy(() => import('./pages/About'))
const Contact = lazy(() => import('./pages/Contact'))
const Privacy = lazy(() => import('./pages/Privacy'))
const NotFound = lazy(() => import('./pages/NotFound'))
const Bookmarks = lazy(() => import('./pages/Bookmarks'))
const History = lazy(() => import('./pages/History'))
// Mascot is very heavy (8 PNGs + animation loop) — load after first paint
const MascotAssistant = lazy(() => import('./components/MascotAssistant'))

const AdminDashboard = lazy(() => import('./pages/admin/Dashboard'))
const AdminGenerator = lazy(() => import('./pages/admin/Generator'))
const AdminContent = lazy(() => import('./pages/admin/Content'))
const ManageArticles = lazy(() => import('./pages/admin/ManageArticles'))
const ManageAnime = lazy(() => import('./pages/admin/ManageAnime'))
const AISettings = lazy(() => import('./pages/admin/AISettings'))
const AdminAnalytics = lazy(() => import('./pages/admin/Analytics'))
const SystemLogs = lazy(() => import('./pages/admin/SystemLogs'))
const BacklinkOps = lazy(() => import('./pages/admin/BacklinkOps'))
const Login = lazy(() => import('./pages/admin/Login'))

// ── Global Suspense Fallback ──
function GlobalLoader() {
  return (
    <div style={{ display: 'flex', justifyContent: 'center', alignItems: 'center', height: '60vh' }}>
      <div className="skeleton" style={{ width: '40px', height: '40px', borderRadius: '50%' }}></div>
    </div>
  )
}

function RootRedirect() {
  const { lang } = useLang();
  const location = useLocation();
  // Avoid redirect loop if it's already a valid lang (shouldn't happen but safe)
  return <Navigate to={`/${lang}${location.pathname === '/' ? '' : location.pathname}`} replace />;
}

function PublicLayout() {
  const { lang: urlLang } = useParams();
  const { lang: ctxLang, setLang, LANG_CYCLE } = useLang();
  const location = useLocation();
  const showMascot = useDelayedMascot(location.pathname);

  // Sync URL lang to context SYNCHRONOUSLY during render so child components
  // always receive the correct translation object on the very first frame.
  // (Using useEffect caused a one-frame flash where t was still the old language.)
  if (LANG_CYCLE.includes(urlLang) && urlLang !== ctxLang) {
    setLang(urlLang);
  }

  if (!LANG_CYCLE.includes(urlLang)) {
      // If the lang param isn't valid (e.g. /post/ryuko hitting here instead of catch-all)
      return <Navigate to={`/${ctxLang}${location.pathname}`} replace />;
  }

  return (
    <>
      <Navbar />
      <main className="main-content">
        <Suspense fallback={<GlobalLoader />}>
          <Outlet />
        </Suspense>
      </main>
      <Footer />
      {showMascot && (
        <Suspense fallback={null}>
          <MascotAssistant />
        </Suspense>
      )}
    </>
  )
}

function PageTracker() {
  const location = useLocation();

  useEffect(() => {
    let visitorId = localStorage.getItem('visitor_id');
    if (!visitorId) {
      visitorId = 'v_' + Math.random().toString(36).substr(2, 9) + Date.now().toString(36);
      localStorage.setItem('visitor_id', visitorId);
    }

    // Do not track admin routes
    if (location.pathname.startsWith('/admin')) return;

    const payload = JSON.stringify({
        page: location.pathname,
        visitorId,
        referrer: document.referrer || ''
    });
    const schedule = window.requestIdleCallback || ((cb) => window.setTimeout(cb, 1200));
    const cancel = window.cancelIdleCallback || window.clearTimeout;
    const id = schedule(() => {
      if (navigator.sendBeacon) {
        const blob = new Blob([payload], { type: 'application/json' });
        navigator.sendBeacon(`${API_BASE}/api/track`, blob);
        return;
      }
      fetch(`${API_BASE}/api/track`, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: payload,
        keepalive: true,
      }).catch(() => {});
    }, { timeout: 4000 });

    return () => cancel(id);
  }, [location.pathname]);

  return null;
}

function App() {
  return (
    <div className="app">
      <PageTracker />
      <Routes>
        {/* Admin Routes take priority */}
        <Route path="/admin/login" element={
          <Suspense fallback={<GlobalLoader />}>
            <Login />
          </Suspense>
        } />
        <Route path="/admin" element={<ProtectedRoute />}>
          <Route element={<AdminLayout />}>
            <Route index element={<Suspense fallback={<GlobalLoader />}><AdminDashboard /></Suspense>} />
            <Route path="generator" element={<Suspense fallback={<GlobalLoader />}><AdminGenerator /></Suspense>} />
            <Route path="content" element={<Suspense fallback={<GlobalLoader />}><AdminContent /></Suspense>} />
            <Route path="articles" element={<Suspense fallback={<GlobalLoader />}><ManageArticles /></Suspense>} />
            <Route path="anime" element={<Suspense fallback={<GlobalLoader />}><ManageAnime /></Suspense>} />
            <Route path="ai-settings" element={<Suspense fallback={<GlobalLoader />}><AISettings /></Suspense>} />
            <Route path="analytics" element={<Suspense fallback={<GlobalLoader />}><AdminAnalytics /></Suspense>} />
            <Route path="system-logs" element={<Suspense fallback={<GlobalLoader />}><SystemLogs /></Suspense>} />
            <Route path="backlinks" element={<Suspense fallback={<GlobalLoader />}><BacklinkOps /></Suspense>} />
          </Route>
        </Route>

        {/* Root Redirect to preferred language */}
        <Route path="/" element={<RootRedirect />} />

        {/* Public Routes — prefixed with language code for SEO */}
        <Route path="/:lang" element={<PublicLayout />}>
          <Route index element={<Home />} />
          <Route path="post/:slug" element={<Post />} />
          <Route path="search" element={<Search />} />
          <Route path="anime" element={<Anime />} />
          <Route path="news" element={<CategoryPage category="新闻资讯" title="新闻资讯" englishTitle="News" />} />
          <Route path="anime-news" element={<CategoryPage category="新番速报" title="新番速报" englishTitle="New Seasons" />} />
          <Route path="classic-anime" element={<CategoryPage category="经典老番" title="经典老番" englishTitle="Classic Anime" />} />
          <Route path="manga" element={<CategoryPage category="漫画资讯" title="漫画资讯" englishTitle="Manga" />} />
          <Route path="reviews" element={<CategoryPage category="影视情报" title="影视情报" englishTitle="Reviews" />} />
          <Route path="rankings" element={<CategoryPage category="排行榜" title="动漫排行榜" englishTitle="Rankings" />} />
          <Route path="guide" element={<CategoryPage category="行业动态" title="行业动态" englishTitle="Industry" />} />
          <Route path="games" element={<CategoryPage category="游戏资讯" title="游戏资讯" englishTitle="Games" />} />
          <Route path="about" element={<About />} />
          <Route path="contact" element={<Contact />} />
          <Route path="privacy" element={<Privacy />} />
          <Route path="bookmarks" element={<Bookmarks />} />
          <Route path="history" element={<History />} />
          <Route path="*" element={<NotFound />} />
        </Route>

        {/* Catch-all for naked paths (e.g. /anime -> /en/anime) */}
        <Route path="*" element={<RootRedirect />} />


      </Routes>
    </div>
  )
}

export default App

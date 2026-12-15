import { StrictMode } from 'react'
import { createRoot } from 'react-dom/client'
import { BrowserRouter } from 'react-router-dom'
import { HelmetProvider } from 'react-helmet-async'
import { SearchProvider } from './context/SearchContext.jsx'
import { AuthProvider } from './context/AuthContext.jsx'
import { PublicUserProvider } from './context/PublicUserContext.jsx'
import { LanguageProvider } from './context/LanguageContext.jsx'
import { BookmarkProvider } from './context/BookmarkContext.jsx'
import './index.css'
import App from './App.jsx'

createRoot(document.getElementById('root')).render(
  <StrictMode>
    <HelmetProvider>
      <BrowserRouter>
        <LanguageProvider>
          <BookmarkProvider>
            <AuthProvider>
              <PublicUserProvider>
                <SearchProvider>
                  <App />
                </SearchProvider>
              </PublicUserProvider>
            </AuthProvider>
          </BookmarkProvider>
        </LanguageProvider>
      </BrowserRouter>
    </HelmetProvider>
  </StrictMode>,
)

import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

// https://vite.dev/config/
export default defineConfig({
  plugins: [react()],
  build: {
    // Raise warning threshold slightly (mascot PNGs are intentionally large)
    chunkSizeWarningLimit: 600,
    rollupOptions: {
      output: {
        entryFileNames: 'assets/[name]-[hash].js',
        chunkFileNames: 'assets/[name]-[hash].js',
        assetFileNames: 'assets/[name]-[hash][extname]',
        manualChunks(id) {
          // Core framework — tiny critical bundle
          if (id.includes('node_modules/react/') || id.includes('node_modules/react-dom/') || id.includes('node_modules/react-router-dom/')) {
            return 'vendor';
          }
          // Heavy charting — admin only
          if (id.includes('node_modules/recharts')) {
            return 'charts';
          }
          // Three.js + VRM — mascot 3D model, loaded on demand
          if (id.includes('node_modules/three') || id.includes('node_modules/@react-three') || id.includes('node_modules/@pixiv/three-vrm')) {
            return 'three-vrm';
          }
          // Mascot images — separate asset chunk so they can be cached long-term
          if (id.includes('/assets/chibi_mascot')) {
            return 'mascot-assets';
          }
        }
      }
    }
  },
  // Inline small assets as base64 only up to 2KB (default 4KB is too aggressive)
  assetsInlineLimit: 2048,
  test: {
    globals: true,
    environment: 'jsdom',
    setupFiles: './src/test/setup.js',
    css: true,
  },
})

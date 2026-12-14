import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'
import { VitePWA } from 'vite-plugin-pwa'

// The web app is a PWA: it can be "installed" to a phone's home screen today,
// and wrapped with Capacitor later for the App Store / Play Store.
export default defineConfig({
  plugins: [
    react(),
    VitePWA({
      registerType: 'autoUpdate',
      includeAssets: ['favicon.svg'],
      manifest: {
        name: 'StudyAI',
        short_name: 'StudyAI',
        description: 'Study from your own course material with grounded practice and spaced repetition.',
        theme_color: '#f4f5f1',
        background_color: '#f4f5f1',
        display: 'standalone',
        start_url: '/',
        icons: [
          { src: 'icon-192.png', sizes: '192x192', type: 'image/png' },
          { src: 'icon-512.png', sizes: '512x512', type: 'image/png' },
          { src: 'icon-512.png', sizes: '512x512', type: 'image/png', purpose: 'maskable' },
        ],
      },
      workbox: { navigateFallbackDenylist: [/^\/api\//] },
    }),
  ],
  server: {
    // During development, forward API calls to the FastAPI server.
    proxy: { '/api': 'http://localhost:8000' },
  },
})

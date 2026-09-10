import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    host: true, // reachable from a phone on the LAN during development
    // Same-origin in production; proxy in dev so the session cookie behaves
    // identically in both.
    proxy: { '/api': 'http://localhost:8000' },
  },
  build: { outDir: 'dist', sourcemap: false },
})

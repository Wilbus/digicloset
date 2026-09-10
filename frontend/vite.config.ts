import { resolve } from 'node:path'
import react from '@vitejs/plugin-react'
import { defineConfig, loadEnv } from 'vite'

export default defineConfig(({ mode }) => {
  // Read the repo-root .env (one level up, and with no prefix filter -- these
  // are not VITE_ vars) so the dev proxy targets the same port docker compose
  // publishes on.
  const env = loadEnv(mode, resolve(process.cwd(), '..'), '')
  const apiPort = env.DIGICLOSET_PORT || '8000'

  return {
    plugins: [react()],
    server: {
      host: true, // reachable from a phone on the LAN during development
      // Same-origin in production; proxy in dev so the session cookie behaves
      // identically in both.
      proxy: { '/api': `http://localhost:${apiPort}` },
    },
    build: { outDir: 'dist', sourcemap: false },
  }
})

// Fossils Studio UI. `npm run dev` serves it on http://localhost:5173.
// The UI calls the API at /api, and this server passes those calls on to the API
// (STUDIO_API_URL, default http://127.0.0.1:8000), so the browser only ever talks to one origin.
import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const apiTarget = process.env.STUDIO_API_URL ?? 'http://127.0.0.1:8000'
const proxy = { '/api': { target: apiTarget } }

export default defineConfig({
  plugins: [react()],
  server: { host: 'localhost', port: 5173, strictPort: true, proxy },
  preview: { host: 'localhost', port: 4173, strictPort: true, proxy },
})

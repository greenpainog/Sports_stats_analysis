// Vite: the dev server (npm run dev), the build (npm run build) and the tests (npm test).
//
// The browser calls /api/...; the dev server forwards those calls to the stats API
// and adds the X-API-Key header itself, so the key never reaches browser code.
//   API_URL  where the API runs (default: the local uvicorn, http://127.0.0.1:8000)
//   API_KEY  the key to send (default: SPORTS_API_KEY from the project's .env)
// Set them in frontend/.env.local (git-ignored) to use the Azure API instead.
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { defineConfig, loadEnv } from 'vite'
import vue from '@vitejs/plugin-vue'

const frontendDir = fileURLToPath(new URL('.', import.meta.url))
const projectEnv = fileURLToPath(new URL('../.env', import.meta.url))

/** SPORTS_API_KEY from the project's .env, or '' when there is none. */
function keyFromProjectEnv() {
  try {
    const line = readFileSync(projectEnv, 'utf8').split(/\r?\n/).find((l) => l.startsWith('SPORTS_API_KEY='))
    return line ? line.slice('SPORTS_API_KEY='.length).trim().replace(/^["']|["']$/g, '') : ''
  } catch {
    return ''
  }
}

export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, frontendDir, '')  // frontend/.env.local, wherever npm was started from
  const target = env.API_URL || 'http://127.0.0.1:8000'
  const key = env.API_KEY || keyFromProjectEnv()

  return {
    plugins: [vue()],
    server: {
      port: 5173,
      proxy: {
        '/api': {
          target,
          changeOrigin: true,
          rewrite: (path) => path.replace(/^\/api/, ''),
          headers: key ? { 'X-API-Key': key } : {},
        },
      },
    },
    test: {
      environment: 'node',
      include: ['src/**/*.test.js'],
    },
  }
})

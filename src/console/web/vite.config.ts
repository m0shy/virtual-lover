import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// https://vite.dev/config/
export default defineConfig({
  plugins: [vue()],
  build: { license: { fileName: 'assets/THIRD-PARTY-LICENSES.md' } },
  // Development and preview never forward requests to the installed stack.
  server: { host: '127.0.0.1' },
})

import { defineConfig } from 'vitest/config'
import vue from '@vitejs/plugin-vue'

export default defineConfig({
  plugins: [vue()],
  server: { host: true, port: 5173, proxy: { '/api': 'http://qa-backend:8000' } },
  build: { outDir: 'dist' },
  test: { environment: 'node' },
})

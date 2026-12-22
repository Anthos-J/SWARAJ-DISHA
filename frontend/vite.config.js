import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// Safeguard #5: ES worker format for MapLibre GL JS + SPA fallback for /vendor-quote/:token
export default defineConfig({
  plugins: [react()],
  appType: 'spa',
  worker: {
    format: 'es',
  },
  server: {
    port: 5173,
    host: true,
    strictPort: true,
  },
  preview: {
    port: 5173,
  },
  build: {
    target: 'esnext',
    chunkSizeWarningLimit: 1800,
  },
});

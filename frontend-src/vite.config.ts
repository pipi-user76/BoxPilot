import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';
import path from 'node:path';

export default defineConfig({
  base: '/ui/',
  plugins: [react()],
  build: {
    outDir: path.resolve(__dirname, '../frontend/dist'),
    emptyOutDir: true,
    sourcemap: false,
    rollupOptions: {
      output: {
        manualChunks: {
          vendor: ['react', 'react-dom', 'react-router-dom'],
          echarts: ['echarts'],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      '/work-drafts': 'http://127.0.0.1:8000',
      '/workspaces': 'http://127.0.0.1:8000',
      '/archive-proposals': 'http://127.0.0.1:8000',
      '/wiki-proposals': 'http://127.0.0.1:8000',
      '/auth': 'http://127.0.0.1:8000',
      '/tasks': 'http://127.0.0.1:8000',
      '/artifacts': 'http://127.0.0.1:8000',
      '/kb': 'http://127.0.0.1:8000',
      '/schedules': 'http://127.0.0.1:8000',
      '/notifications': 'http://127.0.0.1:8000',
      '/tags': 'http://127.0.0.1:8000',
      '/annotations': 'http://127.0.0.1:8000',
      '/health': 'http://127.0.0.1:8000',
    },
  },
});

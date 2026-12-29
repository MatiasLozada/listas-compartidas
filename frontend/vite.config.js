import { defineConfig } from 'vite';

const proxy = { '/api': process.env.LISTAS_API_TARGET || 'http://127.0.0.1:8000' };

export default defineConfig({
  server: { port: 5173, strictPort: true, proxy },
  preview: { port: 4173, strictPort: true, proxy }
});

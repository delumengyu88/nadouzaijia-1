import { fileURLToPath } from 'node:url';
import { defineConfig } from 'vite';
import vue from '@vitejs/plugin-vue';

// Built files ship inside the Python package and are served at /admin/next/.
// The Docker image runs this build; nothing built is committed.
export default defineConfig({
  base: '/admin/next/',
  plugins: [vue()],
  build: {
    outDir: fileURLToPath(new URL('../src/nadou/static/admin/next', import.meta.url)),
    emptyOutDir: true,
    chunkSizeWarningLimit: 2000,
  },
  server: {
    proxy: { '/api': process.env.NADOU_API || 'http://127.0.0.1:8000' },
  },
});

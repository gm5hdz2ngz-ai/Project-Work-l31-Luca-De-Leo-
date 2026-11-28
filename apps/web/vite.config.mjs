// Serve la sola UI universitaria; il proxy inoltra esclusivamente /api al backend del Project Work.
export default {
  cacheDir: '../../.checks/vite-cache',
  server: {host: '127.0.0.1', port: 5176, strictPort: true,
    proxy: {'/api': 'http://127.0.0.1:8016'}},
  preview: {host: '127.0.0.1', port: 4176, strictPort: true,
    proxy: {'/api': 'http://127.0.0.1:8016'}},
};

import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'
import { fileURLToPath, URL } from 'node:url'

export default defineConfig({
  plugins: [react()],
  resolve: {
    // 与 tsconfig 的 paths 保持一致，源码里统一用 @/ 引用
    alias: { '@': fileURLToPath(new URL('./src', import.meta.url)) },
  },
  // 独立 cacheDir：避免沙箱环境清理 node_modules/.vite 时被拦截
  cacheDir: 'node_modules/.vite-dev',
  server: {
    port: 5173,
    // 后端 FastAPI 跑在 8000，开发期走代理避免跨域
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: true },
      '/docs': { target: 'http://127.0.0.1:8000', changeOrigin: true },
    },
  },
  build: {
    outDir: 'dist',
    sourcemap: false,
    chunkSizeWarningLimit: 900,
    rollupOptions: {
      output: {
        // 把体积大且长期不变的依赖拆出去，业务页改动时用户不用重新下载
        manualChunks: {
          react: ['react', 'react-dom', 'react-router-dom'],
          charts: ['recharts'],
        },
      },
    },
  },
})

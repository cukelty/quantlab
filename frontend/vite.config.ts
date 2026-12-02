import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    // 保留浏览器原始 Host（localhost:5173），后端据此判定同源；改 Host 会让 cookie 写请求 403。
    proxy: {
      '/api': { target: 'http://127.0.0.1:8000', changeOrigin: false },
    },
  },
  build: {
    outDir: 'dist',
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        // 手动分块：把"只在一个页面用到"的大依赖拆出去，
        // 首屏只加载框架 + 首页，ECharts / Monaco 在进入对应页面时才拉。
        manualChunks(id) {
          if (!id.includes('node_modules')) return
          if (id.includes('monaco-editor') || id.includes('@monaco-editor')) return 'monaco'
          if (id.includes('echarts') || id.includes('zrender')) return 'echarts'
          if (id.includes('antd') || id.includes('@ant-design') || id.includes('rc-')) return 'antd'
          if (id.includes('react')) return 'react'
          return 'vendor'
        },
      },
    },
  },
})

import { fileURLToPath, URL } from "node:url";
import { defineConfig } from "vite";
import vue from "@vitejs/plugin-vue";

// ============================================================
// Vite 构建配置
// - base "/ui/"：产物由 FastAPI 托管在 /ui 下（index.html 在 /ui，
//   静态资源在 /ui/assets/*），资源引用必须带上这个前缀；
// - outDir 指到 app/static/dist：FastAPI 从那里托管，Dockerfile
//   多阶段构建也从 node 阶段拷贝同名目录；
// - dev 代理：npm run dev 跑在 5173，API 请求转发给本机 8000 的 uvicorn，
//   前端代码里统一写相对路径（/ui/ingest 等），开发与生产行为一致。
// ============================================================
export default defineConfig({
  plugins: [vue()],
  base: "/ui/",
  build: {
    outDir: fileURLToPath(new URL("../app/static/dist", import.meta.url)),
    emptyOutDir: true,
  },
  server: {
    proxy: {
      // 只代理 API 端点；/ui 页面本身由 vite 直接服务（热更新）
      "/ingest": "http://127.0.0.1:8000",
      "/search": "http://127.0.0.1:8000",
      "/reset": "http://127.0.0.1:8000",
      "/delete": "http://127.0.0.1:8000",
      "/ui/ingest": "http://127.0.0.1:8000",
      "/ui/logs": "http://127.0.0.1:8000",
    },
  },
});

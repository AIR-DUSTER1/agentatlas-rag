# agentatlas-rag 生产镜像：多阶段构建
#   阶段一 node：构建 Vue3 管理界面（web/ → app/static/dist）
#   阶段二 python：运行 FastAPI 服务，托管 dist 静态文件
# ============================================================
# ---- 阶段一：前端构建（npm ci 需要 package-lock.json 入库）----
FROM node:20-alpine AS frontend
WORKDIR /build
COPY web/package.json web/package-lock.json ./
RUN npm ci --no-audit --no-fund
COPY web/ ./
RUN npm run build

# ---- 阶段二：Python 运行时 ----
FROM python:3.12-slim
WORKDIR /app

# 先装依赖再拷代码，充分利用镜像层缓存
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app
# 前端构建产物：从 node 阶段拷入（web/ 源码不进运行镜像）
COPY --from=frontend /build/dist ./app/static/dist

EXPOSE 8000
# 容器内必须监听 0.0.0.0 才能被 agentatlas / 宿主机访问
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

# agentatlas-rag 生产镜像：轻量 slim 基础镜像 + 预装依赖
FROM python:3.12-slim

WORKDIR /app

# 先装依赖再拷代码，充分利用镜像层缓存
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

COPY app ./app

EXPOSE 8000
# 容器内必须监听 0.0.0.0 才能被 agentatlas / 宿主机访问
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000"]

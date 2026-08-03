# 量化选股助手 - Railway 部署镜像
# 重点：安装 libgomp1（LightGBM 在 Linux 上需要 OpenMP 库）

FROM python:3.11-slim

# 安装系统依赖（含 libgomp1，LightGBM 必需）
RUN apt-get update && apt-get install -y --no-install-recommends \
    libgomp1 \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app

# 先装依赖（利用 Docker 缓存）
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# 复制代码
COPY . .

# 环境变量：数据目录（挂载卷用）
ENV DATA_DIR=/app/data

# 端口
ENV PORT=8080
EXPOSE 8080

# 启动
CMD ["python", "app.py"]

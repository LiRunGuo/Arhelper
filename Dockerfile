FROM python:3.11-slim AS base

WORKDIR /app

# 安装系统依赖
RUN apt-get update && apt-get install -y --no-install-recommends \
    gcc \
    build-essential \
    && rm -rf /var/lib/apt/lists/*

# 安装 uv（参考 AstrBot 的 Dockerfile）
RUN pip install uv --no-cache-dir

# 复制依赖定义文件
COPY pyproject.toml requirements.txt ./

# 使用 uv 安装依赖（更快）
RUN uv pip install -r requirements.txt --no-cache-dir --system

# 复制项目代码
COPY . .

# 创建非 root 用户（安全最佳实践）
RUN groupadd -r arh && useradd -r -g arh -d /app -s /sbin/nologin arh \
    && mkdir -p data logs \
    && chown -R arh:arh /app

# 数据目录
VOLUME ["/app/data", "/app/logs"]

# 暴露端口
EXPOSE 8900

# 健康检查
HEALTHCHECK --interval=30s --timeout=5s --start-period=10s --retries=3 \
    CMD python -c "import httpx; r = httpx.get('http://localhost:8900/api/health'); assert r.status_code == 200" || exit 1

# 切换到非 root 用户
USER arh

# 启动命令
CMD ["python", "main.py"]

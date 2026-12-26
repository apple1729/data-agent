"""配置读取，对应 Java 版的 application.yml。

阶段 0 只用得到 HOST / PORT / AGENT_URL，其余的键先占好位，
等接数据库和大模型时直接取用。
"""

import os
from pathlib import Path

from dotenv import load_dotenv

PROJECT_ROOT = Path(__file__).resolve().parent.parent
load_dotenv(PROJECT_ROOT / ".env")


# ---------- 服务本身 ----------
HOST = os.getenv("APP_HOST", "0.0.0.0")
PORT = int(os.getenv("APP_PORT", "9933"))


# ---------- A2A 名片 ----------
# 注意 AGENT_URL 是「客户端来调我」的地址，不是「我监听」的地址。
# 默认写 Vite 代理地址（3500），和 Java 版名片一致，前端无需改动。
AGENT_URL = os.getenv("AGENT_URL", "http://localhost:3500/api/a2a/jsonrpc")
AGENT_NAME = os.getenv("AGENT_NAME", "sqlAgent")
AGENT_DESCRIPTION = os.getenv("AGENT_DESCRIPTION", "专业的SQL生成Agent")
AGENT_VERSION = os.getenv("AGENT_VERSION", "1.0")


# ---------- PostgreSQL（阶段 1 用）----------
PG_HOST = os.getenv("PG_HOST", "localhost")
PG_PORT = int(os.getenv("PG_PORT", "5432"))
PG_DATABASE = os.getenv("PG_DATABASE", "data_agent")
PG_USER = os.getenv("PG_USER", "postgres")
PG_PASSWORD = os.getenv("PG_PASSWORD", "postgres")

# SQLAlchemy 用的连接串。postgresql+psycopg 表示用 psycopg3 这个驱动。
DATABASE_URL = (
    f"postgresql+psycopg://{PG_USER}:{PG_PASSWORD}@{PG_HOST}:{PG_PORT}/{PG_DATABASE}"
)


# ---------- 大模型 / 向量（阶段 3 用）----------
DASHSCOPE_API_KEY = os.getenv("DASHSCOPE_API_KEY", "")
DASHSCOPE_BASE_URL = os.getenv(
    "DASHSCOPE_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1"
)
CHAT_BASE_URL = os.getenv("CHAT_BASE_URL") or DASHSCOPE_BASE_URL
CHAT_API_KEY = os.getenv("CHAT_API_KEY") or (DASHSCOPE_API_KEY if CHAT_BASE_URL == DASHSCOPE_BASE_URL else "")
OPENROUTER_URL = "https://openrouter.ai/api/v1"
EMBEDDING_BASE_URL = (os.getenv("EMBEDDING_BASE_URL") or DASHSCOPE_BASE_URL).rstrip("/")
USE_OPENROUTER = EMBEDDING_BASE_URL == OPENROUTER_URL
EMBEDDING_API_KEY = os.getenv("EMBEDDING_API_KEY") or (
    os.getenv("OPENROUTER_API_KEY", "") if USE_OPENROUTER else
    DASHSCOPE_API_KEY if EMBEDDING_BASE_URL == DASHSCOPE_BASE_URL.rstrip("/") else ""
)
CHAT_MODEL = os.getenv("CHAT_MODEL", "deepseek-v4-pro")
# 单次回复最多多少 token。模型偶尔会停不下来，不设上限时一次能写出几万 token，整个任务跟着卡死。
CHAT_MAX_TOKENS = int(os.getenv("CHAT_MAX_TOKENS", "16384"))
# 等一次回复最多多少秒，超时后 SDK 会自动再试两次。慢模型写长报告要几分钟，不能设太短。
CHAT_TIMEOUT = float(os.getenv("CHAT_TIMEOUT", "300"))
EMBEDDING_MODEL = os.getenv("EMBEDDING_MODEL", "text-embedding-v4")
EMBEDDING_DIMENSIONS = int(os.getenv("EMBEDDING_DIMENSIONS", "1024"))

# DashScope 的 text-embedding-v4 一次请求最多处理 10 条文本，超过会报错
EMBEDDING_BATCH_SIZE = int(os.getenv("EMBEDDING_BATCH_SIZE", "10"))

# ---------- Python 沙箱（阶段 4 用）----------
# 执行大模型生成的 Python 代码时用的 Docker 镜像。
# 用项目自带的精简镜像（约 250MB，含 pandas/numpy/scipy），
# 想换回原项目的完整版就改成 continuumio/anaconda3:latest。
PYTHON_SANDBOX_IMAGE = os.getenv(
    "DATA_AGENT_PYTHON_DOCKER_IMAGE", "data-agent-python-sandbox:latest"
)
PYTHON_SANDBOX_MEMORY = os.getenv("DATA_AGENT_PYTHON_MEMORY_LIMIT", "512m")
PYTHON_SANDBOX_TIMEOUT = int(os.getenv("DATA_AGENT_PYTHON_TIMEOUT", "60"))

# 数据文件位置（自包含，不依赖 Java 项目）
DATA_DIR = PROJECT_ROOT / "data" / "bird"
# BIRD 的物理数据库目录（11 个 SQLite 文件，执行 SQL 时用）
BIRD_DB_DIR = DATA_DIR / "dev_databases"
# 整理好的字段说明和取值概况，随代码提交（由 scripts/build_column_notes.py 生成）
COLUMN_NOTES = DATA_DIR / "column_notes.json"

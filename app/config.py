"""
============================================================
config.py — 环境配置（.env / 环境变量读取）
============================================================
所有可调参数集中在这里；.env.example 给出推荐值与示例。
优先级：真实环境变量 > .env 文件 > 代码默认值（pydantic-settings 标准）。
"""
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # ---- HTTP 服务 ----
    host: str = "127.0.0.1"   # Docker 内由 compose 强制 0.0.0.0
    port: int = 8000

    # ---- 鉴权 ----
    # 留空 = 不鉴权（仅限本机自用）；对外暴露必须配置
    rag_api_key: str = ""

    # ---- Milvus ----
    milvus_uri: str = "http://127.0.0.1:19530"
    # 服务端开启鉴权时必填（如外部 Milvus）；留空 = 匿名连接（本机 compose 形态）
    milvus_user: str = ""
    milvus_password: str = ""

    # ---- Embedding（OpenAI 兼容 /embeddings）----
    embedding_base_url: str = ""   # 例 https://api.siliconflow.cn/v1
    embedding_api_key: str = ""
    embedding_model: str = "BAAI/bge-m3"
    embedding_timeout_s: float = 30.0
    embedding_batch_size: int = 64

    # ---- 切块 ----
    chunk_size: int = 500      # 单块目标字符数（含标题前缀预算）
    chunk_overlap: int = 80    # 超长段硬切时的相邻块重叠字符数

    # ---- 分析日志（Web 管理界面）----
    # PostgreSQL 连接串；留空 = 分析日志功能关闭（契约链路不受影响）
    # 例 postgresql://rag:rag@127.0.0.1:5432/rag
    logs_pg_dsn: str = ""

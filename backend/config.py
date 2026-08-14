"""全局配置管理"""

import os
from pathlib import Path
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


class Settings:
    # LLM
    LLM_PROVIDER: str = os.getenv("LLM_PROVIDER", "openai")
    OPENAI_API_KEY: str = os.getenv("OPENAI_API_KEY", "")
    OPENAI_MODEL: str = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
    OPENAI_BASE_URL: str = os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1")

    DEEPSEEK_API_KEY: str = os.getenv("DEEPSEEK_API_KEY", "")
    DEEPSEEK_MODEL: str = os.getenv("DEEPSEEK_MODEL", "deepseek-chat")
    DEEPSEEK_BASE_URL: str = os.getenv("DEEPSEEK_BASE_URL", "https://api.deepseek.com/v1")

    @property
    def llm_api_key(self) -> str:
        return self.DEEPSEEK_API_KEY if self.LLM_PROVIDER == "deepseek" else self.OPENAI_API_KEY

    @property
    def llm_model(self) -> str:
        return self.DEEPSEEK_MODEL if self.LLM_PROVIDER == "deepseek" else self.OPENAI_MODEL

    @property
    def llm_base_url(self) -> str:
        return self.DEEPSEEK_BASE_URL if self.LLM_PROVIDER == "deepseek" else self.OPENAI_BASE_URL

    # 外部服务
    PROMETHEUS_URL: str = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
    LOKI_URL: str = os.getenv("LOKI_URL", "http://localhost:3100")
    # Jaeger HTTP 查询 API 端口是 16686（16685 是 gRPC 端口，HTTP 请求会 502）
    JAEGER_URL: str = os.getenv("JAEGER_URL", "http://localhost:16686")

    # ChromaDB
    CHROMA_PERSIST_DIR: str = os.getenv("CHROMA_PERSIST_DIR", str(BASE_DIR / "backend" / "data" / "chroma_db"))

    # 双层记忆
    CHECKPOINT_DB: str = os.getenv("CHECKPOINT_DB", str(BASE_DIR / "backend" / "data" / "checkpoints.db"))
    CONVERSATIONS_DB: str = os.getenv("CONVERSATIONS_DB", str(BASE_DIR / "backend" / "data" / "conversations.db"))
    DEPLOYMENT_STATE_FILE: str = os.getenv(
        "DEPLOYMENT_STATE_FILE", str(BASE_DIR / "backend" / "data" / "deployment_state.json")
    )
    MEMORY_COLLECTION: str = os.getenv("MEMORY_COLLECTION", "conversation_memories")
    MEMORY_RECALL_TOP_K: int = int(os.getenv("MEMORY_RECALL_TOP_K", "3"))
    MEMORY_RECALL_MIN_SIM: float = float(os.getenv("MEMORY_RECALL_MIN_SIM", "0.5"))
    CONTEXT_RAW_TURNS: int = int(os.getenv("CONTEXT_RAW_TURNS", "6"))

    # 模拟模式：GitHub 变更查询是否直接用 Mock 数据（跳过真实 API 调用，离线可用）
    GITHUB_MOCK_MODE: bool = os.getenv("GITHUB_MOCK_MODE", "true").lower() in ("1", "true", "yes")

    # RAG retrieval mode: "vector" | "hybrid" | "hybrid_rerank"
    RETRIEVAL_MODE: str = os.getenv("RETRIEVAL_MODE", "hybrid")

    # 服务
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))


settings = Settings()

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

    # Kimi（Moonshot）—— OpenAI 兼容接口
    KIMI_API_KEY: str = os.getenv("KIMI_API_KEY", "")
    KIMI_MODEL: str = os.getenv("KIMI_MODEL", "moonshot-v1-32k")
    KIMI_BASE_URL: str = os.getenv("KIMI_BASE_URL", "https://api.moonshot.cn/v1")

    # 兜底改写快模型（Qwen turbo 档）：便宜 + 快，用于口语化 query 改写。
    # 未配置 QWEN_API_KEY 时 rewrite_llm 退回主模型，软兜底功能仍可用。
    QWEN_API_KEY: str = os.getenv("QWEN_API_KEY", "")
    QWEN_MODEL: str = os.getenv("QWEN_MODEL", "qwen-turbo")
    QWEN_BASE_URL: str = os.getenv("QWEN_BASE_URL", "https://dashscope.aliyuncs.com/compatible-mode/v1")

    @property
    def llm_api_key(self) -> str:
        if self.LLM_PROVIDER == "deepseek":
            return self.DEEPSEEK_API_KEY
        if self.LLM_PROVIDER == "kimi":
            return self.KIMI_API_KEY
        return self.OPENAI_API_KEY

    @property
    def llm_model(self) -> str:
        if self.LLM_PROVIDER == "deepseek":
            return self.DEEPSEEK_MODEL
        if self.LLM_PROVIDER == "kimi":
            return self.KIMI_MODEL
        return self.OPENAI_MODEL

    @property
    def llm_base_url(self) -> str:
        if self.LLM_PROVIDER == "deepseek":
            return self.DEEPSEEK_BASE_URL
        if self.LLM_PROVIDER == "kimi":
            return self.KIMI_BASE_URL
        return self.OPENAI_BASE_URL

    # 外部服务
    PROMETHEUS_URL: str = os.getenv("PROMETHEUS_URL", "http://localhost:9090")
    LOKI_URL: str = os.getenv("LOKI_URL", "http://localhost:3100")
    # Jaeger HTTP 查询 API 端口是 16686（16685 是 gRPC 端口，HTTP 请求会 502）
    JAEGER_URL: str = os.getenv("JAEGER_URL", "http://localhost:16686")

    # 服务拓扑知识图谱（Neo4j）。URI 为空 → graph_store 用内存图（离线测试/演示默认）；
    # 设置 NEO4J_URI（如 bolt://localhost:7687）且可连 → analyze_service_impact 走真实 Cypher。
    NEO4J_URI: str = os.getenv("NEO4J_URI", "")
    NEO4J_USER: str = os.getenv("NEO4J_USER", "neo4j")
    NEO4J_PASSWORD: str = os.getenv("NEO4J_PASSWORD", "aiops_password")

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
    # 动态压缩触发阈值（token 估算 ≈ 字符数/2）：对话超出则把全量历史压缩进摘要，
    # 未超出则保留原文不压缩（省 LLM 开销、零信息损失）
    CONTEXT_TOKEN_THRESHOLD: int = int(os.getenv("CONTEXT_TOKEN_THRESHOLD", "6000"))
    # LLM 调用兜底防线：组装后的 prompt token 超限则截断最早内容（保守值，远小于模型真实窗口）
    MAX_CONTEXT_TOKENS: int = int(os.getenv("MAX_CONTEXT_TOKENS", "32768"))

    # 模拟模式：GitHub 变更查询是否直接用 Mock 数据（跳过真实 API 调用，离线可用）
    GITHUB_MOCK_MODE: bool = os.getenv("GITHUB_MOCK_MODE", "true").lower() in ("1", "true", "yes")

    # 工具层请求哈希短缓存（秒）：窗口内相同参数的只读查询直接回缓存，
    # 防 Agent 重试 + 前端刷新 + 多轮重复查询叠加成查询风暴打爆下游
    TOOL_CACHE_TTL: float = float(os.getenv("TOOL_CACHE_TTL", "2.0"))

    # RAG retrieval mode: "hybrid"（主路径，实测 200 条 Recall@10 88% / 188ms）
    #   | "hybrid_rerank"（混合 + 精排，可切换，案例量增或换 GPU 时考虑）
    #   | "vector"（仅向量，精排不可用时的兜底）
    RETRIEVAL_MODE: str = os.getenv("RETRIEVAL_MODE", "hybrid")
    # 检索置信度闸门：最高分低于阈值 → 判定无高置信匹配，不把低分文档喂给 Agent。
    # 稠密分数(1-dist)与精排分数是两个分布，不能用一个阈值通吃，分开标定。
    # 实测分布（本地 100 案例）：相关 top-1 稠密分 0.72~0.79、无关 0.34~0.45 → 默认 0.5 卡在空档
    RETRIEVAL_DENSE_CONFIDENCE: float = float(os.getenv("RETRIEVAL_DENSE_CONFIDENCE", "0.5"))
    # 精排分数默认 0.2：精排模型未本地缓存，未实测标定，上线前需按分数分布调整
    RETRIEVAL_RERANK_CONFIDENCE: float = float(os.getenv("RETRIEVAL_RERANK_CONFIDENCE", "0.2"))

    # 服务
    HOST: str = os.getenv("HOST", "0.0.0.0")
    PORT: int = int(os.getenv("PORT", "8000"))


settings = Settings()

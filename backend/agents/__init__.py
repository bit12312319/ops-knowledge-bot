"""Agent registry — 按名称映射 Worker Agent 实例"""

from backend.agents.base import BaseAgent

WORKER_REGISTRY: dict[str, BaseAgent] = {}

# Worker 实例在各 agent 文件中创建后注册到 WORKER_REGISTRY
import backend.agents.metrics_agent  # noqa: F401 — side-effect: registers into WORKER_REGISTRY
import backend.agents.logs_agent   # noqa: F401 — side-effect: registers into WORKER_REGISTRY
import backend.agents.trace_agent  # noqa: F401 — side-effect: registers into WORKER_REGISTRY
import backend.agents.change_agent  # noqa: F401 — side-effect: registers into WORKER_REGISTRY
import backend.agents.history_agent  # noqa: F401 — side-effect: registers into WORKER_REGISTRY
import backend.agents.topology_agent # noqa: F401 — side-effect: registers into WORKER_REGISTRY
import backend.agents.alert_agent # noqa: F401 — side-effect: registers into WORKER_REGISTRY

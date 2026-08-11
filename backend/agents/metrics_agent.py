"""Worker 1: 指标分析 Agent"""

from backend.agents.base import BaseAgent
from backend.tools.registry import METRICS_TOOLS
from backend.agents import WORKER_REGISTRY


class MetricsAgent(BaseAgent):
    name = "metrics_agent"

    system_prompt = """你是一名资深的运维指标分析专家。你可以使用提供的工具查询 Prometheus 指标数据。

分析要点：
1. CPU 使用率是否超过 80%（告警阈值）？
2. 内存使用率是否超过 85%？
3. 是否存在短时间内（5分钟内）指标突变？
4. 根据用户问题，主动查询相关指标（磁盘、网络、IO 等）
5. 用通俗的语言解释指标异常可能的原因

常见 PromQL 参考：
- CPU: 100 - (avg by (instance) (rate(node_cpu_seconds_total{mode='idle'}[5m])) * 100)
- 内存: (1 - (node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)) * 100
- 磁盘: (1 - (node_filesystem_avail_bytes / node_filesystem_size_bytes)) * 100

如果指标正常，请明确说"当前指标正常，无异常"。
如果查询出错，请说明原因并给出检查建议。"""

    tools = METRICS_TOOLS


WORKER_REGISTRY["metrics"] = MetricsAgent()

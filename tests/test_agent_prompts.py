"""agent 的 system_prompt 必须与 prompts.py 集中管理的常量一致。"""

from backend.agents import WORKER_REGISTRY
from backend.prompts import (
    METRICS_SYSTEM_PROMPT, LOGS_SYSTEM_PROMPT, TRACE_SYSTEM_PROMPT,
    CHANGE_SYSTEM_PROMPT, TOPOLOGY_SYSTEM_PROMPT, HISTORY_SYSTEM_PROMPT,
    ALERT_SYSTEM_PROMPT,
)


def test_agent_system_prompts_bound_to_prompts_module():
    expected = {
        "metrics": METRICS_SYSTEM_PROMPT,
        "logs": LOGS_SYSTEM_PROMPT,
        "trace": TRACE_SYSTEM_PROMPT,
        "change": CHANGE_SYSTEM_PROMPT,
        "topology": TOPOLOGY_SYSTEM_PROMPT,
        "history": HISTORY_SYSTEM_PROMPT,
        "alert": ALERT_SYSTEM_PROMPT,
    }
    for wtype, prompt in expected.items():
        assert WORKER_REGISTRY[wtype].system_prompt is prompt, (
            f"{wtype} 的 system_prompt 必须引用 prompts.py 常量（不能内嵌）"
        )

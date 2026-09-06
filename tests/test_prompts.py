"""prompts.py 契约测试：13 个常量可导入、占位符完整、模板可格式化。"""

import backend.prompts as prompts

CONSTANTS = [
    "SUMMARY_PROMPT", "SUPERVISOR_ROUTER_PROMPT", "SIGNAL_EXTRACT_PROMPT",
    "EXTRACT_PROMPT", "METRICS_SYSTEM_PROMPT", "LOGS_SYSTEM_PROMPT",
    "TRACE_SYSTEM_PROMPT", "CHANGE_SYSTEM_PROMPT", "TOPOLOGY_SYSTEM_PROMPT",
    "HISTORY_SYSTEM_PROMPT", "HISTORY_REWRITE_PROMPT",
    "ACTION_PROPOSE_PROMPT", "ACTION_REJECT_PROMPT",
]


def test_all_prompt_constants_present_and_nonempty():
    for name in CONSTANTS:
        assert hasattr(prompts, name), f"缺少常量 {name}"
        assert str(getattr(prompts, name)).strip(), f"{name} 为空"


def test_router_prompt_placeholders_format_ok():
    text = prompts.SUPERVISOR_ROUTER_PROMPT
    for ph in ("{round}", "{user_query}", "{round_history}"):
        assert ph in text, f"缺少占位符 {ph}"
    # 占位符齐全，格式化不抛 KeyError
    prompts.SUPERVISOR_ROUTER_PROMPT.format(round=0, user_query="q", round_history="h")


def test_extract_prompt_placeholders_format_ok():
    text = prompts.EXTRACT_PROMPT
    for ph in ("{old_summary}", "{user_query}", "{final_answer}"):
        assert ph in text, f"缺少占位符 {ph}"
    prompts.EXTRACT_PROMPT.format(old_summary="s", user_query="q", final_answer="a")


def test_extract_memory_uses_central_prompt():
    """extract.py 必须引用 prompts.py 的同一份常量，不允许再有一份内嵌副本。"""
    from backend.memory import extract as extract_mod

    assert extract_mod.EXTRACT_FACTS_PROMPT is prompts.EXTRACT_FACTS_PROMPT
    assert extract_mod.EXTRACT_SUMMARY_PROMPT is prompts.EXTRACT_SUMMARY_PROMPT


def test_action_propose_prompt_format_ok():
    text = prompts.ACTION_PROPOSE_PROMPT
    for ph in ("{user_query}", "{final_answer}"):
        assert ph in text, f"缺少占位符 {ph}"
    prompts.ACTION_PROPOSE_PROMPT.format(user_query="q", final_answer="a")


def test_action_propose_prompt_has_four_actions():
    from backend.prompts import ACTION_PROPOSE_PROMPT
    for name in ["clear_cache", "scale_service", "restart_service", "rollback_service"]:
        assert name in ACTION_PROPOSE_PROMPT, f"prompt 必须包含动作 {name}"
    assert "risk_level" not in ACTION_PROPOSE_PROMPT, "risk 由代码确定性映射，prompt 不应要求 LLM 输出"
    assert "commit_id" in ACTION_PROPOSE_PROMPT
    assert "replicas" in ACTION_PROPOSE_PROMPT


def test_action_reject_prompt_nonempty():
    assert str(prompts.ACTION_REJECT_PROMPT).strip()


def test_metrics_prompt_mentions_anomaly_detector():
    text = prompts.METRICS_SYSTEM_PROMPT
    assert "detect_metric_anomaly" in text
    assert "异常时间窗" in text
    assert "三算法" in text or "3-Sigma" in text

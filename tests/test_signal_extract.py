"""信号提取节点（signal_extract_node）标注集测试。

用 fake 决策 LLM 模拟"正确提取"，验证节点的编排逻辑：
基础提取、只填空字段、跨轮补填、只取最近一轮、LLM 失败降级、信号全满跳过、空结果。
测试确定性、可复现，不依赖真实 LLM。

对应面试/简历点：信号字段驱动的多 Agent 信息传递 —— "信号提取在 N 个标注场景下全部通过"。
"""

import asyncio
import re

import pytest

import backend.factory
from backend.supervisor import SignalExtraction, signal_extract_node


# ---------------------------------------------------------------------------
# 工具：fake 决策 LLM
# ---------------------------------------------------------------------------

class _ExtractStub:
    """模拟 with_structured_output 返回的可调用对象（有 .invoke 方法）。"""

    def __init__(self, extractor):
        self._extractor = extractor

    def invoke(self, messages):
        text = messages[-1].content
        return self._extractor(text)


def _patch_llm(monkeypatch, extractor):
    """把 backend.factory.decision_llm 换成 fake（signal_extract_node 运行时 from import 会读到）。"""

    class FakeLLM:
        def with_structured_output(self, schema, method=None):
            return _ExtractStub(extractor)

    monkeypatch.setattr(backend.factory, "decision_llm", FakeLLM())


def _run(state: dict) -> dict:
    """同步执行信号提取节点。"""
    return asyncio.run(signal_extract_node(state))


# ---------------------------------------------------------------------------
# 标注用例：worker 结果摘要 → 期望提取的信号
# ---------------------------------------------------------------------------

_SERVICES = ("inventory-service", "payment-service", "order-service", "gateway")


def _extract_from_text(text: str) -> SignalExtraction:
    """模拟一个"正确提取"的决策 LLM：按 SIGNAL_EXTRACT_PROMPT 规则从摘要里抽信号。

    只认 02:03-02:08 这种明确时间范围，不认"5 秒"这类单点。
    """
    service = next((s for s in _SERVICES if s in text), None)
    m = re.search(r"\d{2}:\d{2}-\d{2}:\d{2}", text)
    time_range = m.group(0) if m else None
    return SignalExtraction(fault_service=service, anomaly_time_range=time_range)


# 标注集：(worker 结果摘要, 期望提取到的信号 dict)
LABELED_CASES = [
    (
        "[logs] 大量上游超时日志指向 inventory-service，时间窗口 02:03-02:08",
        {"fault_service": "inventory-service", "anomaly_time_range": "02:03-02:08"},
    ),
    (
        "[trace] payment-service 的 charge 调用耗时 5.2 秒，状态 ERROR",
        {"fault_service": "payment-service", "anomaly_time_range": None},
    ),
    (
        "[metrics] p99 在 02:03-02:08 区间持续高于基线",
        {"fault_service": None, "anomaly_time_range": "02:03-02:08"},
    ),
    (
        "[trace] 未发现异常调用链",
        {"fault_service": None, "anomaly_time_range": None},
    ),
    (
        "[logs] gateway 出现 504，上游超时",
        {"fault_service": "gateway", "anomaly_time_range": None},
    ),
]


@pytest.mark.parametrize("summary,expected", LABELED_CASES)
def test_labeled_extraction(monkeypatch, summary, expected):
    """标注集：给定 worker 摘要，节点应把 fake 提取出的信号写入对应空字段。"""
    _patch_llm(monkeypatch, _extract_from_text)
    state = {
        "round_results": [{"round": 0, "worker": "logs", "summary": summary}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert update.get("fault_service", None) == expected["fault_service"]
    assert update.get("anomaly_time_range", None) == expected["anomaly_time_range"]


# ---------------------------------------------------------------------------
# 编排逻辑测试
# ---------------------------------------------------------------------------

def test_only_fills_empty_fields(monkeypatch):
    """只填一次：fault_service 已有值，新轮次提到别的服务不覆盖，只补空缺的窗口。"""
    def extractor(text):
        return SignalExtraction(fault_service="payment-service", anomaly_time_range="05:00-05:10")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 1, "worker": "trace", "summary": "payment-service 最慢，05:00-05:10"}],
        "fault_service": "inventory-service",  # 已被上一轮填过
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert "fault_service" not in update, "已有故障服务不应被覆盖"
    assert update.get("anomaly_time_range") == "05:00-05:10"


def test_promotion_across_rounds(monkeypatch):
    """跨轮补填：Round 0 trace 没查到服务，Round 1 logs 发现服务 → 补填 fault_service。"""
    def extractor(text):
        return SignalExtraction(fault_service="inventory-service", anomaly_time_range=None)

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [
            {"round": 0, "worker": "trace", "summary": "未发现调用链"},
            {"round": 1, "worker": "logs", "summary": "大量超时日志指向 inventory-service"},
        ],
        "fault_service": None,  # Round 0 后仍为空
        "anomaly_time_range": "02:03-02:08",
        "change_time_window": None,
    }
    update = _run(state)
    assert update.get("fault_service") == "inventory-service", "Logs 事后发现应补填"


def test_only_reads_latest_round(monkeypatch):
    """只取最近一轮：Round 0 提到 gateway，Round 1 提到 inventory，应取 Round 1 的结果。"""
    def extractor(text):
        return SignalExtraction(fault_service="inventory-service", anomaly_time_range=None)

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [
            {"round": 0, "worker": "metrics", "summary": "gateway 504"},
            {"round": 1, "worker": "logs", "summary": "inventory-service OOM"},
        ],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert update.get("fault_service") == "inventory-service"


def test_extracts_change_time_window(monkeypatch):
    """变更时间窗口：Change Worker 结果中的部署/提交时间范围 → 填 change_time_window。"""
    def extractor(text):
        return SignalExtraction(change_time_window="01:52-02:10")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 1, "worker": "change", "summary": "提交 abc1234 发生在 01:52-02:10"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert update.get("change_time_window") == "01:52-02:10"


def test_llm_failure_degrades_gracefully(monkeypatch):
    """LLM 失败 → 静默降级返回空 dict，不影响链路。"""
    def extractor(text):
        raise RuntimeError("llm down")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 0, "worker": "metrics", "summary": "p99 飙升"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    assert _run(state) == {}


def test_skips_when_all_signals_filled(monkeypatch):
    """信号全填满 → 不调 LLM，直接返回空。"""
    called = {"n": 0}

    def extractor(text):
        called["n"] += 1
        return SignalExtraction()

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 0, "worker": "logs", "summary": "x"}],
        "fault_service": "a",
        "anomaly_time_range": "b",
        "change_time_window": "c",
    }
    assert _run(state) == {}
    assert called["n"] == 0, "信号全满不应调用 LLM"


def test_empty_round_results_returns_empty():
    """round_results 为空 → 直接返回空，不调 LLM。"""
    state = {
        "round_results": [],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    assert _run(state) == {}


# ---------------------------------------------------------------------------
# 信号校验屏障：LLM 提取的服务名写回 State 前过注册表校验
# ---------------------------------------------------------------------------

def test_hallucinated_service_name_degrades(monkeypatch):
    """LLM 幻觉出注册表外服务名（foo-service）→ 不写 State，fault_service 保持空，链路继续。

    对应面试/简历点：错误服务名不污染排查链，拓扑按硬门槛跳过，最坏多走一条更宽的查询路。
    """
    def extractor(text):
        return SignalExtraction(fault_service="foo-service", anomaly_time_range=None)

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 0, "worker": "trace", "summary": "foo-service 耗时 4.8s"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert "fault_service" not in update, "幻觉服务名不应写回 State"
    assert update == {}, "该场景不应写入任何信号"


def test_short_service_name_normalized_to_canonical(monkeypatch):
    """LLM 提取短名 inventory → 归一化为注册表规范名 inventory-service 写回。"""
    def extractor(text):
        return SignalExtraction(fault_service="inventory", anomaly_time_range=None)

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 0, "worker": "trace", "summary": "inventory 耗时 4.8s"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert update.get("fault_service") == "inventory-service"


def test_canonical_service_name_still_written(monkeypatch):
    """注册表内服务名照常写回 —— 校验屏障不影响正常信号传递（Demo 主链路）。"""
    def extractor(text):
        return SignalExtraction(fault_service="inventory-service", anomaly_time_range="02:03-02:08")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 0, "worker": "trace", "summary": "inventory-service 耗时 4.8s"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert update.get("fault_service") == "inventory-service"
    assert update.get("anomaly_time_range") == "02:03-02:08"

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


@pytest.fixture(autouse=True)
def _clean_amp_state():
    """每个测试后清空 call_log 与 msg 注册表，防 AMP 状态串扰。"""
    yield
    from backend.amp.call_log import call_log
    from backend.supervisor.service_registry import clear_msg_registry
    call_log.clear()
    clear_msg_registry()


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
    """LLM 失败 → 信号不提取，但 REPORT 消息仍确定性生成（不依赖 LLM），链路不炸。"""
    def extractor(text):
        raise RuntimeError("llm down")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 0, "worker": "metrics", "summary": "p99 飙升"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    # 信号字段为空（LLM 失败），但 REPORT 消息已生成
    assert "fault_service" not in update
    msgs = update.get("protocol_messages") or []
    assert len(msgs) == 1
    assert msgs[0]["type"] == "REPORT"
    assert msgs[0]["source"] == "metrics"


def test_skips_when_all_signals_filled(monkeypatch):
    """信号全填满 → 不调 LLM（省调用），但 REPORT 消息仍生成。"""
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
    update = _run(state)
    assert called["n"] == 0, "信号全满不应调用 LLM"
    # 信号字段已满不覆盖，但 REPORT 消息仍写回（协议消息每轮都要生成）
    assert "fault_service" not in update
    msgs = update.get("protocol_messages") or []
    assert len(msgs) == 1
    assert msgs[0]["source"] == "logs"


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
    # 信号不写，但 REPORT 消息仍生成（source=trace 是合法 worker）
    msgs = update.get("protocol_messages") or []
    assert len(msgs) == 1
    assert msgs[0]["source"] == "trace"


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


def test_hallucinated_time_range_degrades(monkeypatch):
    """LLM 幻觉出格式非法的时间窗口（"下午3点"）→ 不写 State，anomaly_time_range 保持空。

    对应面试/简历点：错误时间窗口不污染排查方向，与幻觉服务名降级同理。
    """
    def extractor(text):
        return SignalExtraction(fault_service="inventory-service", anomaly_time_range="下午3点")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 0, "worker": "logs", "summary": "下午3点出现大量超时"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert update.get("fault_service") == "inventory-service"
    assert "anomaly_time_range" not in update, "格式非法的时间窗口不应写回 State"


def test_hallucinated_change_time_window_degrades(monkeypatch):
    """LLM 幻觉出格式非法的变更时间窗口（"昨天下午"）→ 不写 State。"""
    def extractor(text):
        return SignalExtraction(change_time_window="昨天下午")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 1, "worker": "change", "summary": "昨天下午有提交"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert "change_time_window" not in update, "格式非法的变更时间窗口不应写回 State"
    # 信号不写，但 REPORT 消息仍生成
    msgs = update.get("protocol_messages") or []
    assert len(msgs) == 1
    assert msgs[0]["source"] == "change"


def test_time_range_with_spaces_still_written(monkeypatch):
    """合法时间窗口带空格（"02:03 - 02:08"）照常写回 —— 校验不能误杀有效信号。"""
    def extractor(text):
        return SignalExtraction(anomaly_time_range="02:03 - 02:08")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 0, "worker": "metrics", "summary": "02:03 - 02:08 p99 飙升"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    assert update.get("anomaly_time_range") == "02:03 - 02:08"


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


# ---------------------------------------------------------------------------
# AMP 协议格式化 —— REPORT references 关联 call_id / ASK / PROPOSE / 幻觉拦截
# ---------------------------------------------------------------------------

def test_report_references_tool_call_ids(monkeypatch):
    """REPORT 消息的 references 关联该 Worker 本轮的工具 call_id（工具层 → 证据层可追溯）。"""
    from backend.amp.call_log import call_log

    def extractor(text):
        return SignalExtraction()

    _patch_llm(monkeypatch, extractor)
    # 模拟 metrics worker 在 round 0 的工具调用
    call_log.record("call_aaa", "query_prometheus", "{}", "ok", 0.1, "success", "metrics", 0)
    state = {
        "round_results": [{"round": 0, "worker": "metrics", "summary": "p99 飙升"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    msgs = update.get("protocol_messages") or []
    assert len(msgs) == 1
    assert msgs[0]["type"] == "REPORT"
    assert msgs[0]["source"] == "metrics"
    assert "call_aaa" in msgs[0]["references"], "REPORT 应引用该 Worker 的工具 call_id"


def test_ask_message_produced(monkeypatch):
    """LLM 提取出 ask → 生成 ASK 消息写回 State。"""
    def extractor(text):
        return SignalExtraction(ask="OOM 是根因还是表象？需要继续深挖吗？")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 0, "worker": "logs", "summary": "发现 OOM 堆栈"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    msgs = update.get("protocol_messages") or []
    types = [m["type"] for m in msgs]
    assert "ASK" in types, f"应产出 ASK 消息，实际 {types}"
    ask = next(m for m in msgs if m["type"] == "ASK")
    assert "OOM 是根因还是表象" in ask["payload"]["question"]


def test_propose_message_produced(monkeypatch):
    """LLM 提取出 propose → 生成 PROPOSE 消息写回 State。"""
    def extractor(text):
        return SignalExtraction(propose="建议回滚 commit abc1234，参考分页查询方案")

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [{"round": 2, "worker": "change", "summary": "定位到 abc1234"}],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    msgs = update.get("protocol_messages") or []
    types = [m["type"] for m in msgs]
    assert "PROPOSE" in types, f"应产出 PROPOSE 消息，实际 {types}"
    prop = next(m for m in msgs if m["type"] == "PROPOSE")
    assert "回滚" in prop["payload"]["suggestion"]


def test_report_generated_per_worker(monkeypatch):
    """最近一轮有多个 Worker → 每个 Worker 一条 REPORT（并行扇出收敛后统一格式化）。"""
    def extractor(text):
        return SignalExtraction()

    _patch_llm(monkeypatch, extractor)
    state = {
        "round_results": [
            {"round": 0, "worker": "metrics", "summary": "CPU 正常"},
            {"round": 0, "worker": "trace", "summary": "payment 慢"},
        ],
        "fault_service": None,
        "anomaly_time_range": None,
        "change_time_window": None,
    }
    update = _run(state)
    msgs = update.get("protocol_messages") or []
    sources = {m["source"] for m in msgs if m["type"] == "REPORT"}
    assert {"metrics", "trace"} <= sources, f"每个 Worker 一条 REPORT，实际 {sources}"

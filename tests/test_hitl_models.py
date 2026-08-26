"""HITL 数据层测试 —— State 新字段 + ProposedAction/ActionProposal 模型。"""
from backend.supervisor.models import ActionProposal, ProposedAction, SupervisorState


def test_proposed_action_rollback_instantiation():
    a = ProposedAction(
        action_type="rollback_service",
        target_service="inventory-service",
        commit_id="b8c3e2f",
        description="回滚全量加载改动",
        risk_level="high",
    )
    assert a.action_type == "rollback_service"
    assert a.target_service == "inventory-service"
    assert a.commit_id == "b8c3e2f"


def test_action_proposal_has_action_with_action():
    p = ActionProposal(
        has_action=True,
        action={"action_type": "restart_service", "target_service": "payment-service", "description": "重启支付服务"},
    )
    assert p.has_action is True
    assert p.action.target_service == "payment-service"


def test_proposed_action_scale_with_replicas():
    a = ProposedAction(
        action_type="scale_service", target_service="inventory-service",
        replicas=4, description="流量高峰扩容",
    )
    assert a.action_type == "scale_service"
    assert a.replicas == 4


def test_proposed_action_rollback_requires_commit_optional():
    a = ProposedAction(action_type="rollback_service", target_service="inventory-service", description="回滚")
    assert a.commit_id is None  # 模型层面可选；必填校验在 validate_action_params（Task 6）


def test_state_accepts_execution_mode():
    s: SupervisorState = {"user_query": "q", "execution_mode": "auto"}
    assert s["execution_mode"] == "auto"


def test_action_proposal_no_action():
    p = ActionProposal(has_action=False)
    assert p.has_action is False
    assert p.action is None


def test_state_accepts_new_fields():
    # TypedDict 运行时只是 dict —— 断言字段可用、不强制存在
    s: SupervisorState = {"user_query": "q", "proposed_action": None, "action_result": None, "execution_mode": "auto"}
    assert s["proposed_action"] is None
    assert s["action_result"] is None
    assert s["execution_mode"] == "auto"

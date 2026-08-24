"""AMP（Agent Message Protocol）—— 多 Agent 消息协议 + 工具调用追踪。

独立叶子包，只依赖标准库 / pydantic / langchain_core，不 import 任何 supervisor / tools 代码，
避免与 supervisor/__init__.py 的急切重导出形成循环导入。

职责：
- call_log.py：会话级工具调用日志（call_id → 工具名/参数/结果/耗时/状态/worker/round）+ contextvars 注入
- models.py：消息模型（MessageType / AgentMessage）+ 双重校验函数
"""

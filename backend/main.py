"""
FastAPI 入口 —— SSE 流式推送 + REST API
"""

import asyncio
import json
import logging
import uuid
from pathlib import Path

from fastapi import FastAPI, Body
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sse_starlette.sse import EventSourceResponse
from langchain_core.messages import HumanMessage
from langgraph.types import Command
from langgraph.errors import GraphInterrupt

from backend.config import settings
from backend.supervisor import get_graph, SupervisorState
from backend.tools.chroma_tool import get_collection_stats

logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# 过滤 uvicorn 的 /metrics 404 日志
class MetricsFilter(logging.Filter):
    def filter(self, record):
        return "/metrics" not in record.getMessage()

logging.getLogger("uvicorn.access").addFilter(MetricsFilter())

app = FastAPI(title="运维知识库助手", version="0.1.0")

# CORS（本地 Demo 用 * 即可；allow_credentials=True 与 * 冲突，已移除 credentials）
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.on_event("shutdown")
async def shutdown_event():
    """关闭 AsyncSqliteSaver 常驻连接。

    否则其 aiosqlite 后台线程在进程退出时仍存活（非守护线程），
    Python 会一直等待 → Ctrl+C 后进程卡住不退、端口不释放。
    """
    try:
        from backend.supervisor import get_graph
        graph = await get_graph()
        conn = getattr(graph.checkpointer, "conn", None)
        if conn is not None:
            await conn.close()
            logger.info("已关闭 AsyncSqliteSaver 连接")
    except Exception as e:
        logger.warning("关闭 checkpointer 连接失败（忽略）: %s", e)


# ═══════════════════════════════════════════════════════════
# Health
# ═══════════════════════════════════════════════════════════

@app.get("/health")
async def health():
    return {"status": "ok", "service": "ops-knowledge-bot"}


@app.get("/api/stats")
async def stats():
    """知识库统计 + 服务状态"""
    chroma_stats = get_collection_stats()
    return {
        "chromadb": chroma_stats,
        "prometheus_url": settings.PROMETHEUS_URL,
        "loki_url": settings.LOKI_URL,
        "jaeger_url": settings.JAEGER_URL,
        "llm_provider": settings.LLM_PROVIDER,
        "llm_model": settings.llm_model,
    }


# ═══════════════════════════════════════════════════════════
# Chat (SSE Streaming)
# ═══════════════════════════════════════════════════════════

async def _heartbeat_events():
    """SSE 心跳 —— 每 15s 一个 ping，最长 30 分钟，防长 LLM 调用被代理断开。"""
    for i in range(120):
        await asyncio.sleep(15)
        yield {"event": "ping", "data": "{}"}


async def _sse_events(graph_gen, heartbeat_gen=None):
    """合并 graph 流与心跳流；graph 结束则整体结束。"""
    queue = asyncio.Queue()

    async def feed(agen, label):
        try:
            async for item in agen:
                await queue.put((label, item))
        except Exception:
            pass
        finally:
            await queue.put((label, None))

    if heartbeat_gen is None:
        heartbeat_gen = _heartbeat_events()
    feed_graph = asyncio.create_task(feed(graph_gen, "graph"))
    feed_heartbeat = asyncio.create_task(feed(heartbeat_gen, "heartbeat"))
    while True:
        label, item = await queue.get()
        if item is None:
            if label == "graph":
                if not feed_heartbeat.done():
                    feed_heartbeat.cancel()
                return
        else:
            yield item


@app.post("/api/chat/stream")
async def chat_stream(payload: dict = Body(...)):
    """SSE 流式聊天 —— 实时推送 Supervisor 和 Worker 的执行过程"""
    query = payload.get("query", "")
    conversation_id = payload.get("conversation_id") or str(uuid.uuid4())
    if not query:
        return JSONResponse({"error": "query is required"}, status_code=400)
    if len(query) > 5000:
        return JSONResponse({"error": "query too long, max 5000 characters"}, status_code=400)

    async def event_generator():
        graph = await get_graph()
        thread_id = conversation_id
        config = {"configurable": {"thread_id": thread_id}}

        initial_state = _build_initial_state(query, conversation_id=thread_id)

        async def run_graph():
            try:
                yield {
                    "event": "start",
                    "data": json.dumps(
                        {"type": "start", "query": query, "conversation_id": conversation_id},
                        ensure_ascii=False,
                    ),
                }

                async for event in graph.astream_events(initial_state, config=config, version="v2"):
                    event_type = event.get("event", "")

                    if event_type == "on_chain_start":
                        name = event.get("name", "")
                        if name == "memory_recall":
                            yield {
                                "event": "memory_recall",
                                "data": json.dumps({"type": "memory_recall"}, ensure_ascii=False),
                            }
                        elif name == "worker_executor":
                            input_data = event.get("data", {}).get("input", {})
                            yield {
                                "event": "worker_start",
                                "data": json.dumps({
                                    "type": "worker_start",
                                    "name": input_data.get("worker_type", name),
                                    "round": input_data.get("round", 0),
                                    "instruction": input_data.get("instruction", ""),
                                }, ensure_ascii=False),
                            }
                            logger.info(f"Worker started: {input_data.get('worker_type', name)} (Round {input_data.get('round', 0)})")
                        elif name == "supervisor_router":
                            input_data = event.get("data", {}).get("input", {})
                            yield {
                                "event": "round_start",
                                "data": json.dumps({
                                    "type": "round_start",
                                    "round": input_data.get("round", 0),
                                }, ensure_ascii=False),
                            }
                            logger.info(f"Round {input_data.get('round', 0)} started")

                    elif event_type == "on_chain_end":
                        name = event.get("name", "")
                        output = event.get("data", {}).get("output", {})

                        if name == "worker_executor" and output:
                            input_data = event.get("data", {}).get("input", {})
                            # Determine worker_type from the output keys
                            worker_type = None
                            for k in ["metrics_result", "logs_result", "trace_result",
                                      "change_result", "history_result", "topology_result"]:
                                if k in output:
                                    worker_type = k.replace("_result", "")
                                    break
                            # Fallback: get worker_type from input
                            if not worker_type:
                                worker_type = input_data.get("worker_type", "unknown")

                            analysis = ""
                            for k in ["metrics_result", "logs_result", "trace_result",
                                      "change_result", "history_result", "topology_result"]:
                                if k in output and output[k]:
                                    analysis = output[k]
                                    break
                            if not analysis:
                                analysis = output.get("analysis", str(output))

                            yield {
                                "event": "worker_done",
                                "data": json.dumps({
                                    "type": "worker_done",
                                    "name": worker_type,
                                    "round": input_data.get("round", 0),  # 与 worker_start 同源，前端双重匹配
                                    "output": analysis if isinstance(analysis, str) else str(analysis),
                                    "result_key": f"{worker_type}_result" if worker_type else name,
                                }, ensure_ascii=False),
                            }
                            logger.info(f"Worker done: {worker_type}")

                        elif name == "supervisor_router" and output:
                            decision = output.get("supervisor_decision", {})
                            yield {
                                "event": "round_end",
                                "data": json.dumps({
                                    "type": "round_end",
                                    "reasoning": decision.get("reasoning", "") if isinstance(decision, dict) else "",
                                }, ensure_ascii=False),
                            }

                        elif name == "summary" and output:
                            final_answer = output.get("final_answer", "")
                            if final_answer:
                                yield {
                                    "event": "final_answer",
                                    "data": json.dumps({
                                        "type": "final_answer",
                                        "content": final_answer,
                                        "degraded_workers": event.get("data", {}).get("input", {}).get("degraded_workers") or [],
                                    }, ensure_ascii=False),
                                }

                        elif name == "action_execute" and output:
                            # 低风险动作自动执行：action_execute 节点正常结束（medium/high 会 interrupt，
                            # 不产生 on_chain_end）。必须把 action_result + execution_mode 推给前端，
                            # 否则 [自动执行（低风险）]…恢复验证 这段结果在初始流里静默丢失。
                            action_result = output.get("action_result")
                            if action_result:
                                yield {
                                    "event": "action_result",
                                    "data": json.dumps({
                                        "type": "action_result",
                                        "content": action_result,
                                        "execution_mode": output.get("execution_mode"),  # auto/approved/None(拒绝)
                                    }, ensure_ascii=False),
                                }
                                logger.info("action_result 推送（execution_mode=%s）", output.get("execution_mode"))

                        elif name == "signal_extract" and output:
                            # AMP 消息链：signal_extract 产出 protocol_messages → 推给前端渲染
                            msgs = output.get("protocol_messages") or []
                            if msgs:
                                yield {
                                    "event": "amp_message",
                                    "data": json.dumps({
                                        "type": "amp_message",
                                        "messages": msgs,
                                    }, ensure_ascii=False),
                                }

                        elif name == "memory_extract" and output:
                            summary = output.get("conversation_summary", "")
                            yield {
                                "event": "memory_extract",
                                "data": json.dumps({
                                    "type": "memory_extract",
                                    "summary": summary,
                                }, ensure_ascii=False),
                            }

            except GraphInterrupt:
                # 图在 action_execute 冻结等待审批：静默结束，由下方 aget_state 检查补发事件
                pass
            except Exception as e:
                logger.error(f"Graph execution error: {e}", exc_info=True)
                yield {
                    "event": "error",
                    "data": json.dumps({
                        "type": "error",
                        "message": "诊断过程出错，请稍后重试",
                    }, ensure_ascii=False),
                }

            # 流结束后检查是否有挂起的审批（interrupt 静默结束时不抛异常）
            snapshot = await graph.aget_state(config)
            pending = None
            try:
                if snapshot.next and snapshot.tasks:
                    interrupts = snapshot.tasks[0].interrupts
                    if interrupts:
                        pending = interrupts[0].value
            except Exception:
                pending = None
            if pending:
                payload = dict(pending)
                payload["type"] = "approval_pending"
                yield {
                    "event": "approval_pending",
                    "data": json.dumps(payload, ensure_ascii=False),
                }

            yield {
                "event": "end",
                "data": json.dumps({"type": "end"}, ensure_ascii=False),
            }

        heartbeat_gen = _heartbeat_events()
        async for item in _sse_events(run_graph(), heartbeat_gen):
            yield item

    return EventSourceResponse(event_generator())


# ═══════════════════════════════════════════════════════════
# Chat (Non-streaming fallback)
# ═══════════════════════════════════════════════════════════

def _build_initial_state(query: str, conversation_id: str = "") -> SupervisorState:
    """构建初始 State（SSE 和非流式共用）"""
    # 新查询开始：重置会话级 call_id 日志 + AMP msg 注册表（防跨查询残留污染证据链）
    from backend.amp.call_log import call_log
    from backend.supervisor.service_registry import clear_msg_registry
    call_log.clear()
    clear_msg_registry()

    return {
        "messages": [HumanMessage(content=query)],
        "user_query": query,
        "conversation_id": conversation_id,
        # 注意：conversation_summary 不进 initial state（D10）。
        # 一旦写入 None 会覆盖 checkpointer 里已保存的摘要，导致短期记忆每轮被清零。
        "recalled_memories": None,
        "worker_type": None,
        "metrics_result": None,
        "logs_result": None,
        "trace_result": None,
        "change_result": None,
        "history_result": None,
        "topology_result": None,
        "metrics_available": False,
        "logs_available": False,
        "trace_available": False,
        "change_available": False,
        "history_available": False,
        "topology_available": False,
        "final_answer": None,
        # 这些是 reducer 通道（round: max / round_results、degraded_workers: add）。
        # 传 None / -1 触发对应 reducer 的重置分支，清掉 checkpointer 里上个查询的残留，
        # 否则 max(旧,0)=旧、旧值+[]=旧值，轮次与结果摘要会跨查询累积（延续会话反复"全部未分发"）
        "degraded_workers": None,      # _add_degraded_workers: None → []
        "anomaly_time_range": None,
        "fault_service": None,
        "change_time_window": None,
        "round": -1,                   # _max_round: -1 → 0
        "round_results": None,         # _add_round_results: None → []
        "protocol_messages": None,     # _add_round_results: None → []（AMP 消息链重置）
        "supervisor_decision": None,
        "instruction": None,
    }


@app.post("/api/chat")
async def chat(payload: dict = Body(...)):
    """非流式聊天（降级方案，用于不需要 SSE 的场景）"""
    query = payload.get("query", "")
    conversation_id = payload.get("conversation_id") or str(uuid.uuid4())
    if not query:
        return JSONResponse({"error": "query is required"}, status_code=400)
    if len(query) > 5000:
        return JSONResponse({"error": "query too long"}, status_code=400)

    graph = await get_graph()
    config = {"configurable": {"thread_id": conversation_id}}
    initial_state = _build_initial_state(query, conversation_id=conversation_id)

    try:
        final_state = await graph.ainvoke(initial_state, config=config)
        return {
            "answer": final_state.get("final_answer", "未生成回答"),
            "degraded_workers": final_state.get("degraded_workers") or [],
            "workers": {
                "metrics": final_state.get("metrics_result"),
                "logs": final_state.get("logs_result"),
                "trace": final_state.get("trace_result"),
                "change": final_state.get("change_result"),
                "history": final_state.get("history_result"),
                "topology": final_state.get("topology_result"),
            },
        }
    except Exception as e:
        logger.error(f"Chat error: {e}", exc_info=True)
        return JSONResponse(
            {"error": str(e), "answer": "诊断过程出错，请稍后重试"},
            status_code=500,
        )


@app.post("/api/chat/resume")
async def chat_resume(payload: dict = Body(...)):
    """审批续跑 —— 用 Command(resume=...) 在同一 thread_id 上继续被中断的图。"""
    conversation_id = payload.get("conversation_id") or ""
    decision = payload.get("decision", "")
    comment = payload.get("comment", "")
    if not conversation_id:
        return JSONResponse({"error": "conversation_id is required"}, status_code=400)
    if decision not in ("approve", "reject"):
        return JSONResponse({"error": "decision must be approve or reject"}, status_code=400)

    async def event_generator():
        graph = await get_graph()
        config = {"configurable": {"thread_id": conversation_id}}

        # 校验线程存在且确实被中断（否则 404）
        try:
            snapshot = await graph.aget_state(config)
            if not (snapshot.tasks and snapshot.tasks[0].interrupts):
                yield {"event": "error", "data": json.dumps(
                    {"type": "error", "message": "该会话没有待审批的动作"}, ensure_ascii=False)}
                yield {"event": "end", "data": json.dumps({"type": "end"})}
                return
        except Exception as e:
            logger.error("resume 前 aget_state 失败: %s", e)
            yield {"event": "error", "data": json.dumps(
                {"type": "error", "message": "会话状态读取失败"}, ensure_ascii=False)}
            yield {"event": "end", "data": json.dumps({"type": "end"})}
            return

        async def run_graph():
            yield {"event": "resume_start", "data": json.dumps(
                {"type": "resume_start", "conversation_id": conversation_id, "decision": decision},
                ensure_ascii=False)}
            try:
                resume_payload = {"decision": decision, "comment": comment}
                async for event in graph.astream_events(
                    Command(resume=resume_payload), config=config, version="v2"
                ):
                    if event.get("event") == "on_chain_end":
                        name = event.get("name", "")
                        output = event.get("data", {}).get("output", {})
                        if name == "action_execute" and output.get("action_result"):
                            yield {"event": "action_result", "data": json.dumps({
                                "type": "action_result", "content": output["action_result"],
                                "execution_mode": output.get("execution_mode")},
                                ensure_ascii=False)}
                        elif name == "memory_extract" and output.get("conversation_summary"):
                            yield {"event": "memory_extract", "data": json.dumps({
                                "type": "memory_extract", "summary": output["conversation_summary"]},
                                ensure_ascii=False)}
            except Exception as e:
                logger.error("resume 执行错误: %s", e, exc_info=True)
                yield {"event": "error", "data": json.dumps(
                    {"type": "error", "message": "续跑过程出错，请稍后重试"}, ensure_ascii=False)}
            yield {"event": "end", "data": json.dumps({"type": "end"}, ensure_ascii=False)}

        async for item in _sse_events(run_graph()):
            yield item

    return EventSourceResponse(event_generator())


# ═══════════════════════════════════════════════════════════
# 会话管理 API（双层记忆 —— 历史查看 + 删除）
# ═══════════════════════════════════════════════════════════

_delete_locks: dict[str, asyncio.Lock] = {}


def _get_delete_lock(conversation_id: str) -> asyncio.Lock:
    """按会话 id 的删除互斥锁（避免并发 DELETE 互相干扰）。"""
    if conversation_id not in _delete_locks:
        _delete_locks[conversation_id] = asyncio.Lock()
    return _delete_locks[conversation_id]


@app.get("/api/conversations")
async def list_conversations():
    """会话列表（id、标题、摘要、updated_at）。"""
    from backend.memory.store import async_list_conversations
    return {"conversations": await async_list_conversations()}


@app.get("/api/conversations/{conversation_id}")
async def get_conversation(conversation_id: str):
    """会话完整消息 + 每轮 Worker 执行摘要（round_data）。"""
    from backend.memory.store import async_get_conversation
    conv = await async_get_conversation(conversation_id)
    if conv is None:
        return JSONResponse({"error": "conversation not found"}, status_code=404)
    return conv


@app.delete("/api/conversations/{conversation_id}")
async def delete_conversation(conversation_id: str):
    """删除会话：顺序删除 ChromaDB → SQLite → checkpointer。

    跨库无事务边界，采用顺序删除 + 失败记录；不存在也算成功（200 幂等）。
    """
    async with _get_delete_lock(conversation_id):
        failures = []

        # 1) ChromaDB 记忆
        try:
            from backend.memory.recall import delete_memories
            await asyncio.to_thread(delete_memories, conversation_id)
        except Exception as e:
            failures.append(f"chroma: {e}")
            logger.error("删除会话 %s ChromaDB 记忆失败: %s", conversation_id, e)

        # 2) SQLite 对话库
        try:
            from backend.memory.store import async_delete_conversation_rows
            await async_delete_conversation_rows(conversation_id)
        except Exception as e:
            failures.append(f"sqlite: {e}")
            logger.error("删除会话 %s SQLite 记录失败: %s", conversation_id, e)

        # 3) checkpointer 线程状态
        try:
            graph = await get_graph()
            if graph.checkpointer is not None and hasattr(graph.checkpointer, "adelete_thread"):
                try:
                    await graph.checkpointer.adelete_thread(conversation_id)
                except NotImplementedError:
                    # langgraph 0.3.14 的 SqliteSaver/AsyncSqliteSaver 未实现 adelete_thread
                    # （base 默认 raise NotImplementedError）。线程残留无害，会话已从列表消失。
                    logger.warning("checkpointer 未实现 adelete_thread（跳过，残留线程无害）: %s", conversation_id)
        except Exception as e:
            failures.append(f"checkpointer: {e}")
            logger.error("删除会话 %s checkpointer 线程失败: %s", conversation_id, e)

        if failures:
            return JSONResponse(
                {"status": "partial", "conversation_id": conversation_id, "failures": failures},
                status_code=500,
            )
        return {"status": "deleted", "conversation_id": conversation_id}


@app.post("/api/conversations/{conversation_id}/correction")
async def submit_correction(conversation_id: str, payload: dict = Body(...)):
    """运维纠正根因结论 → 写回长期记忆（带【人工纠正】标记）。

    会话不存在 → 404；ChromaDB 不可用 → degraded（add_correction 内部已降级不抛）。
    """
    corrected = (payload.get("corrected_conclusion") or "").strip()
    original = (payload.get("original_conclusion") or "").strip()
    if not corrected:
        return JSONResponse({"error": "corrected_conclusion is required"}, status_code=400)

    from backend.memory.store import async_get_conversation
    if await async_get_conversation(conversation_id) is None:
        return JSONResponse({"error": "conversation not found"}, status_code=404)

    try:
        from backend.memory.correction import add_correction
        await asyncio.to_thread(add_correction, conversation_id, corrected, original)
    except Exception as e:
        logger.error("写入纠错记忆失败: %s", e)
        return {"status": "degraded", "message": "记忆写入失败，请检查 ChromaDB"}
    return {"status": "ok"}


# ═══════════════════════════════════════════════════════════
# Entry
# ═══════════════════════════════════════════════════════════

if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "backend.main:app",
        host=settings.HOST,
        port=settings.PORT,
        reload=True,
        reload_dirs=[str(Path(__file__).resolve().parent)],
    )

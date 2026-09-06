"""Tool 基类 -- 统一工具接口、错误处理、超时、结果截断"""

import asyncio
import inspect
import json
import logging
import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass
from typing import Any, Callable, Optional, Type

from pydantic import BaseModel
from langchain_core.tools import StructuredTool
from mcp.types import Tool as McpTool
from backend.config import settings
from backend.tools.errors import ToolErrorCode
from backend.tools.short_ttl_cache import ShortTTLCache

logger = logging.getLogger(__name__)

MAX_RESULT_LENGTH = 4000

# 工具层请求哈希短缓存（防重试风暴）：所有工具共享，key 含工具名 → 单汇聚点。
# Agent 超时重试 + 前端刷新重发 + 多轮重复查询叠加时，窗口内相同查询直接回缓存，
# 不再放大成 3-5 次打向下游。只读工具缓存返回值天然安全。
_tool_cache = ShortTTLCache(ttl=settings.TOOL_CACHE_TTL)


class CircuitBreaker:
    """工具层熔断器（CLOSED / OPEN / HALF_OPEN）——防"持续失败仍反复撞下游"。

    区别于 retry/降级：当某工具连续 failure_threshold 次整次调用失败后进入 OPEN，
    在 open_window 内直接短路（不再调下游，快速返回降级文案）；冷却期后 HALF_OPEN
    放一次探测流量，成功转 CLOSED、失败重新 OPEN。危险写工具旁路（见 breaker_for）。
    """

    def __init__(self, failure_threshold: int = 3, open_window: float = 30.0,
                 name: str = ""):
        self.failure_threshold = failure_threshold
        self.open_window = open_window
        self.name = name
        self.state = "closed"          # closed | open | half_open
        self.failures = 0
        self.opened_at = 0.0

    def allow(self, now: float | None = None) -> bool:
        """本次调用能否放行。OPEN 且冷却期未过 → False（短路）；冷却期过 → 转 HALF_OPEN 放探测。"""
        now = time.time() if now is None else now
        if self.state == "open":
            if now - self.opened_at >= self.open_window:
                self.state = "half_open"
                return True
            return False
        return True

    def on_success(self) -> None:
        self.failures = 0
        self.state = "closed"

    def on_failure(self, now: float | None = None) -> None:
        now = time.time() if now is None else now
        if self.state == "half_open":       # 探测失败 → 重新 OPEN
            self.state = "open"
            self.opened_at = now
            self.failures = 1
            return
        self.failures += 1
        if self.failures >= self.failure_threshold:
            self.state = "open"
            self.opened_at = now


# 按工具名维护熔断器。危险写工具返回 None（短路会静默跳过已批准的写操作，绝不接受）。
_BREAKERS: dict[str, CircuitBreaker] = {}


def breaker_for(name: str, dangerous: bool = False) -> CircuitBreaker | None:
    if dangerous:
        return None
    b = _BREAKERS.get(name)
    if b is None:
        b = _BREAKERS[name] = CircuitBreaker(name=name)
    return b


def reset_breakers() -> None:
    """测试隔离：清空全部熔断器状态。"""
    _BREAKERS.clear()


@dataclass
class ToolConfig:
    """工具配置

    timeout:     执行超时（秒）
    max_retries: 失败后最大重试次数
    retry_delay: 重试间隔（秒）
    """
    timeout: float = 10.0
    max_retries: int = 1
    retry_delay: float = 0.5


class BaseTool(ABC):
    """运维工具基类

    两种使用方式：

    1. 子类方式::

        class GetCpuUsageTool(BaseTool):
            name = "get_cpu_usage"
            description = "获取当前 CPU 使用率"
            async def execute(self) -> dict: ...

    2. 装饰器方式::

        @tool_action(name="get_cpu_usage", description="获取当前 CPU 使用率")
        async def get_cpu_usage_action() -> dict: ...

    tool_type 标注数据来源: "http" | "sdk" | "local_file"

    to_langchain_tool() 自动生成 LangChain StructuredTool。
    to_mcp_tool() 自动生成 MCP Tool 定义。
    """

    name: str
    description: str
    tool_type: str = "http"
    dangerous: bool = False
    input_schema: Optional[Type[BaseModel]] = None

    def __init__(self, config: Optional[ToolConfig] = None) -> None:
        self.config = config or ToolConfig()

    # ------------------------------------------------------------------
    # 子类必须实现
    # ------------------------------------------------------------------

    @abstractmethod
    async def execute(self, **kwargs) -> Any:
        """执行工具核心逻辑，返回 dict / list[dict] / str"""
        ...

    async def __call__(self, **kwargs: Any) -> str:
        """直接调用工具实例，等价于 _run()（带超时/重试/截断）"""
        return await self._run(**kwargs)

    # ------------------------------------------------------------------
    # 内部工具方法
    # ------------------------------------------------------------------

    @staticmethod
    def _serialize_result(result: Any) -> str:
        """将工具返回值序列化为 JSON 字符串，超长自动截断"""
        """如果是str正常输出，如果是list或者dict转换为json，其他的转化为str"""
        if isinstance(result, str):
            return result[:MAX_RESULT_LENGTH]
        try:
            return json.dumps(result, ensure_ascii=False, default=str)[:MAX_RESULT_LENGTH]
        except Exception:
            return str(result)[:MAX_RESULT_LENGTH]

    # ------------------------------------------------------------------
    # 统一调用入口（带超时、错误捕获、结果截断）
    # ------------------------------------------------------------------

    async def _run(self, **kwargs: Any) -> str:
        """供 LangChain / MCP 调用的统一入口（短缓存去重 + 超时/重试/截断 + call_id 追踪）"""
        # 请求哈希短缓存：工具名 + 参数JSON(排序) 做 key，窗口内相同查询直接回缓存。
        # 缓存命中不算新调用（重复查询），不生成 call_id、不记 call_log。
        # 只读工具才计算 cache_key；dangerous 写工具旁路缓存，不白算。
        if not self.dangerous:
            cache_key = f"{self.name}:{json.dumps(kwargs, sort_keys=True, default=str)}"
            cached = _tool_cache.get(cache_key)
            if cached is not None:
                logger.debug("[%s] 命中短缓存 (ttl=%.1fs)", self.name, _tool_cache.ttl)
                return cached

        # 熔断器：OPEN 且冷却期内 → 短路，不再调下游（危险写工具无熔断器）
        breaker = breaker_for(self.name, self.dangerous)
        if breaker is not None and not breaker.allow():
            logger.warning("[%s] 熔断保护：短路跳过调用（冷却期内）", self.name)
            return json.dumps(
                {"error": f"熔断保护: {self.name} 连续失败已短路，冷却期内跳过调用", "tool": self.name,
                 "error_type": ToolErrorCode.CIRCUIT_OPEN},
                ensure_ascii=False,
            )

        # call_id 全链路：每次真实工具调用分配唯一 ID，记录到会话级 call_log，
        # signal_extract 生成 AMP 消息时写入 references，实现工具层 → 证据层可追溯。
        from backend.amp.call_log import call_log, get_context

        call_id = uuid.uuid4().hex[:12]
        worker, round_no = get_context()
        args_preview = json.dumps(kwargs, ensure_ascii=False, default=str)[:200]
        t_start = time.monotonic()

        error_code = ToolErrorCode.UNKNOWN
        last_error: Optional[Exception] = None
        for attempt in range(self.config.max_retries + 1):
            #异步执行execute 超时就抛出以一个异常
            try:
                result = await asyncio.wait_for(
                    self.execute(**kwargs),
                    timeout=self.config.timeout,
                )
                result_str = self._serialize_result(result)
                if breaker is not None:
                    breaker.on_success()
                if not self.dangerous:
                    _tool_cache.set(cache_key, result_str)  # 只缓存成功结果（写工具不缓存）
                call_log.record(
                    call_id, self.name, args_preview, result_str,
                    time.monotonic() - t_start, "success", worker, round_no,
                )
                return result_str
            except asyncio.TimeoutError:
                logger.warning(
                    "[%s] attempt %d/%d: 超时 (%.1fs)",
                    self.name, attempt + 1, self.config.max_retries + 1,
                    self.config.timeout,
                )
                error_code = ToolErrorCode.TIMEOUT
                last_error = TimeoutError(f"工具调用超时 ({self.config.timeout}s)")
            except Exception as exc:
                logger.warning(
                    "[%s] attempt %d/%d: %s",
                    self.name, attempt + 1, self.config.max_retries + 1, exc,
                )
                last_error = exc

            if attempt < self.config.max_retries:
                await asyncio.sleep(self.config.retry_delay)

        logger.error("[%s] 全部 %d 次尝试失败", self.name, self.config.max_retries + 1)
        error_json = json.dumps(
            {"error": str(last_error), "tool": self.name, "error_type": error_code},
            ensure_ascii=False,
        )
        call_log.record(
            call_id, self.name, args_preview, error_json,
            time.monotonic() - t_start, "error", worker, round_no,
        )
        if breaker is not None:
            breaker.on_failure()
        return error_json

    # ------------------------------------------------------------------
    # LangChain 导出
    # ------------------------------------------------------------------

    def to_langchain_tool(self) -> StructuredTool:
        """自动生成 LangChain StructuredTool。

        必须显式传 args_schema：从 execute 的真实签名（__signature__）推断。
        否则 LangChain 会从 _run 的 **kwargs 推断出 {kwargs: object}，
        导致 LLM 按 {"kwargs": {...}} 传参 —— _query_prometheus() got unexpected kwarg 'kwargs'。
        """
        return StructuredTool.from_function(
            func=None,
            coroutine=self._run,
            name=self.name,
            description=self.description,
            args_schema=self._build_args_schema(),
        )

    def _infer_execute_params(self) -> list[tuple[str, type, object]]:
        """统一遍历 execute 方法签名 → [(参数名, 注解类型, 默认值)]。

        default 为 inspect.Parameter.empty 表示必填；否则为可选参数的真实默认值。
        LangChain / MCP 双导出共用同一份参数推断，避免逻辑重复（单一事实来源）。
        """
        sig = inspect.signature(type(self).execute)
        params = []
        for param_name, param in sig.parameters.items():
            if param_name == "self":
                continue
            annotation = (
                param.annotation
                if param.annotation is not inspect.Parameter.empty
                else str
            )
            params.append((param_name, annotation, param.default))
        return params

    def _build_args_schema(self):
        """从 execute 方法签名构建 Pydantic args_schema。"""
        from pydantic import create_model

        fields = {}
        for param_name, annotation, default in self._infer_execute_params():
            if default is inspect.Parameter.empty:
                fields[param_name] = (annotation, ...)  # 必填
            else:
                fields[param_name] = (annotation, default)
        return create_model(f"{self.name}_args", **fields)

    # ------------------------------------------------------------------
    # MCP 导出
    # ------------------------------------------------------------------

    def to_mcp_tool(self) -> McpTool:
        """自动生成 MCP Tool 定义"""
        return McpTool(
            name=self.name,
            description=self.description,
            inputSchema=self._build_input_schema(),
        )

    def _build_input_schema(self) -> dict:
        """从 execute 方法签名推断 MCP inputSchema (JSON Schema)"""
        properties: dict[str, dict] = {}
        required: list[str] = []

        _type_map = {str: "string", int: "integer", float: "number", bool: "boolean"}

        for param_name, annotation, default in self._infer_execute_params():
            json_type = _type_map.get(annotation, "string")
            properties[param_name] = {"type": json_type}
            if default is inspect.Parameter.empty:
                required.append(param_name)

        return {
            "type": "object",
            "properties": properties,
            "required": required,
        }


# ---------------------------------------------------------------------------
# 装饰器：快速定义工具
# ---------------------------------------------------------------------------

def tool_action(
    *, name: str, description: str, tool_type: str = "http", config: Optional[ToolConfig] = None,
    dangerous: bool = False,
) -> Callable:
    """装饰器：将 async 函数转为可调用的 BaseTool 实例

    被装饰的函数可以直接 `await tool(...)` 调用，
    也可以通过 `tool.to_langchain_tool()` / `tool.to_mcp_tool()` 导出。

    用法::

        @tool_action(name="get_cpu_usage", description="获取当前 CPU 使用率")
        async def get_cpu_usage_action() -> dict:
            return await query_prometheus("100 - (avg ...)")
    """
    def decorator(func):
        sig = inspect.signature(func)

        async def _execute(self, **kwargs):
            return await func(**kwargs)
        _execute.__signature__ = sig  # LangChain 据此推断参数 schema

        tool_cls = type(func.__name__, (BaseTool,), {
            "name": name,
            "description": description,
            "tool_type": tool_type,
            "dangerous": dangerous,
            "execute": _execute,
        })
        return tool_cls(config=config)
    return decorator

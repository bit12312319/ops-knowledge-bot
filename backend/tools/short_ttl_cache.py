"""短时间内存缓存 —— 工具层请求哈希去重，防重试风暴打爆下游。

面试/简历点：Agent 超时重试 + 前端刷新重发 + 多轮重复查询叠加，
会把 1 次查询放大成 3-5 次打向 Prometheus/Loki。在工具调用入口
（_run 汇聚点）按"工具名 + 参数哈希"做窗口内缓存，只读工具缓存返回值天然安全。

与 request_id 幂等的分工：读操作重复只是浪费，共享结果即可 → 哈希缓存；
写操作重复是灾难，才需要 request_id 保证只执行一次。两类操作用两种机制。
"""

import time
import logging

logger = logging.getLogger(__name__)


class ShortTTLCache:
    """TTL 内存缓存：key → (写入时间戳, 值)，过期自动失效。"""

    def __init__(self, ttl: float = 2.0):
        self.ttl = ttl
        self._store: dict[str, tuple[float, str]] = {}

    def get(self, key: str):
        entry = self._store.get(key)
        if entry is None:
            return None
        ts, value = entry
        if time.monotonic() - ts > self.ttl:
            del self._store[key]
            return None
        return value

    def set(self, key: str, value: str) -> None:
        self._store[key] = (time.monotonic(), value)

    def clear(self) -> None:
        self._store.clear()

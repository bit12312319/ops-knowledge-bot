"""SQLite 对话库 —— 会话与消息的持久化存储。

独立于 LangGraph checkpointer：这里保存的是"可读日志"（会话列表、
每轮问答、Worker 执行摘要），checkpointer 保存的是 LangGraph 引擎状态。
"""

import asyncio
import json
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

from backend.config import settings

_lock = threading.Lock()
_db_path: Optional[Path] = None
_initialized = False


def _get_db_path() -> Path:
    global _db_path
    if _db_path is None:
        _db_path = Path(settings.CONVERSATIONS_DB)
    return _db_path


def _connect() -> sqlite3.Connection:
    path = _get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    return conn


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def init_db() -> None:
    """建表（幂等）。"""
    global _initialized
    if _initialized:
        return
    path = _get_db_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    with _lock:
        if _initialized:
            return
        conn = sqlite3.connect(str(path))
        try:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS conversations (
                    id         TEXT PRIMARY KEY,
                    title      TEXT,
                    summary    TEXT,
                    created_at TEXT,
                    updated_at TEXT
                );

                CREATE TABLE IF NOT EXISTS messages (
                    id              INTEGER PRIMARY KEY AUTOINCREMENT,
                    conversation_id TEXT NOT NULL,
                    role            TEXT NOT NULL,
                    content         TEXT NOT NULL,
                    round_data      TEXT,
                    created_at      TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_messages_conversation
                    ON messages(conversation_id);
                """
            )
            conn.commit()
        finally:
            conn.close()
        _initialized = True


def _ensure_initialized() -> None:
    """所有对外操作前调用，保证生产路径无需外部显式建表。"""
    if not _initialized:
        init_db()


def upsert_conversation(
    conversation_id: str,
    title: Optional[str] = None,
    summary: Optional[str] = None,
) -> None:
    """插入或更新会话（title/summary 为 None 时保留原值）。"""
    _ensure_initialized()
    with _lock, _connect() as conn:
        row = conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        now = _now()
        if row is None:
            conn.execute(
                "INSERT INTO conversations (id, title, summary, created_at, updated_at) VALUES (?, ?, ?, ?, ?)",
                (conversation_id, title or "", summary or "", now, now),
            )
        else:
            new_title = title if title is not None else row["title"]
            new_summary = summary if summary is not None else row["summary"]
            conn.execute(
                "UPDATE conversations SET title = ?, summary = ?, updated_at = ? WHERE id = ?",
                (new_title, new_summary, now, conversation_id),
            )


def add_message(
    conversation_id: str,
    role: str,
    content: str,
    round_data: Optional[list] = None,
) -> None:
    """追加一条消息；round_data 为 JSON 文本（Worker 执行摘要列表）。"""
    _ensure_initialized()
    with _lock, _connect() as conn:
        conn.execute(
            "INSERT INTO messages (conversation_id, role, content, round_data, created_at) VALUES (?, ?, ?, ?, ?)",
            (
                conversation_id,
                role,
                content,
                json.dumps(round_data, ensure_ascii=False) if round_data is not None else None,
                _now(),
            ),
        )
        conn.execute(
            "UPDATE conversations SET updated_at = ? WHERE id = ?",
            (_now(), conversation_id),
        )


def list_conversations() -> list[dict]:
    """会话列表，按 updated_at 倒序。"""
    _ensure_initialized()
    with _lock, _connect() as conn:
        rows = conn.execute(
            "SELECT id, title, summary, updated_at FROM conversations ORDER BY updated_at DESC"
        ).fetchall()
        return [dict(r) for r in rows]


def get_conversation(conversation_id: str) -> Optional[dict]:
    """会话详情：conversation + messages（按时间正序）。"""
    _ensure_initialized()
    with _lock, _connect() as conn:
        conv = conn.execute(
            "SELECT * FROM conversations WHERE id = ?", (conversation_id,)
        ).fetchone()
        if conv is None:
            return None
        msgs = conn.execute(
            "SELECT id, role, content, round_data, created_at FROM messages "
            "WHERE conversation_id = ? ORDER BY id ASC",
            (conversation_id,),
        ).fetchall()
        result = dict(conv)
        result["messages"] = [
            {
                **dict(m),
                "round_data": json.loads(m["round_data"]) if m["round_data"] else None,
            }
            for m in msgs
        ]
        return result


def delete_conversation_rows(conversation_id: str) -> None:
    """删除会话及其消息；不存在不算失败（幂等）。"""
    _ensure_initialized()
    with _lock, _connect() as conn:
        conn.execute("DELETE FROM messages WHERE conversation_id = ?", (conversation_id,))
        conn.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,))


async def async_add_message(
    conversation_id: str,
    role: str,
    content: str,
    round_data: Optional[list] = None,
) -> None:
    """异步包装 add_message（供 memory_extract 节点使用）。"""
    await asyncio.to_thread(add_message, conversation_id, role, content, round_data)


async def async_upsert_conversation(
    conversation_id: str,
    title: Optional[str] = None,
    summary: Optional[str] = None,
) -> None:
    """异步包装 upsert_conversation。"""
    await asyncio.to_thread(upsert_conversation, conversation_id, title, summary)


async def async_get_conversation(conversation_id: str) -> Optional[dict]:
    """异步包装 get_conversation。"""
    return await asyncio.to_thread(get_conversation, conversation_id)


async def async_list_conversations() -> list[dict]:
    """异步包装 list_conversations。"""
    return await asyncio.to_thread(list_conversations)


async def async_delete_conversation_rows(conversation_id: str) -> None:
    """异步包装 delete_conversation_rows。"""
    await asyncio.to_thread(delete_conversation_rows, conversation_id)

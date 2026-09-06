"""共享 fixture：临时 SQLite / ChromaDB，避免污染真实数据。

注意：不用 pytest 的 tmp_path —— 中文用户名下其基准目录
C:\\Windows\\Temp\\pytest-of-<user> 可能无写权限（WinError 5），
改用 tempfile.mkdtemp() 自建可写目录。
"""

import sys
import tempfile
from pathlib import Path

import pytest

# 让测试能 import backend（tests 与 backend 同级）
ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# 提前加载 .env（HF_HOME / HF_HUB_OFFLINE 等），让模型库按正确缓存路径离线加载，
# 否则 huggingface_hub 会以默认缓存路径(~/.cache/huggingface)查找模型，找不到 reranker
import backend.config  # noqa: F401,E402


@pytest.fixture(autouse=True)
def _clear_tool_cache():
    """每个测试后清空工具层哈希缓存 + AMP call_log/msg 注册表，防止 A 测试状态漏给 B。"""
    from backend.tools import base as base_mod
    from backend.amp.call_log import call_log
    from backend.supervisor.service_registry import clear_msg_registry

    yield
    base_mod._tool_cache.clear()
    base_mod.reset_breakers()
    call_log.clear()
    clear_msg_registry()


@pytest.fixture()
def temp_data_dirs():
    """把 backend 数据目录指到临时目录（checkpoints/conversations/chroma）。"""
    from backend.config import settings

    tmp = Path(tempfile.mkdtemp(prefix="memory-test-"))
    old = {
        "checkpoint": settings.CHECKPOINT_DB,
        "conversations": settings.CONVERSATIONS_DB,
        "chroma": settings.CHROMA_PERSIST_DIR,
    }
    settings.CHECKPOINT_DB = str(tmp / "checkpoints.db")
    settings.CONVERSATIONS_DB = str(tmp / "conversations.db")
    settings.CHROMA_PERSIST_DIR = str(tmp / "chroma_db")

    # 重置模块级缓存的 db_path 与 Chroma client：两者都按 settings 懒加载，
    # 若不重置，settings 改了但缓存仍指向旧路径/旧临时目录，测试之间互相污染
    from backend.memory import store
    store._db_path = None
    from backend.tools import chroma_tool
    chroma_tool._client = None

    yield tmp

    settings.CHECKPOINT_DB = old["checkpoint"]
    settings.CONVERSATIONS_DB = old["conversations"]
    settings.CHROMA_PERSIST_DIR = old["chroma"]
    store._db_path = None
    store._initialized = False
    chroma_tool._client = None

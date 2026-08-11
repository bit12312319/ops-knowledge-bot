"""拓扑工具 -- 加载微服务拓扑 JSON 数据"""

import json
from pathlib import Path


def load_topology() -> dict:
    """加载拓扑数据"""
    topology_file = Path(__file__).parent.parent / "data" / "topology.json"
    try:
        with open(topology_file, "r", encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"error": "拓扑文件不存在"}

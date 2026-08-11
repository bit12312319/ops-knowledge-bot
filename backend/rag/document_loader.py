"""文档加载器 —— 从 knowledge_base 目录加载运维案例 JSON"""

import json
import os
from pathlib import Path
from typing import List

KNOWLEDGE_BASE_DIR = Path(__file__).parent.parent / "data" / "knowledge_base"


def load_case(file_path: str) -> dict:
    """加载单个案例 JSON 文件"""
    with open(file_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_all_cases() -> List[dict]:
    """加载知识库中全部案例"""
    cases = []
    if not KNOWLEDGE_BASE_DIR.exists():
        return cases

    for filename in sorted(os.listdir(KNOWLEDGE_BASE_DIR)):
        if filename.endswith(".json"):
            file_path = KNOWLEDGE_BASE_DIR / filename
            try:
                case = load_case(str(file_path))
                cases.append(case)
            except Exception as e:
                print(f"Warning: 跳过 {filename}: {e}")

    return cases


def case_to_document(case: dict) -> str:
    """将案例转为适合嵌入的文本。拼接症状 + 根因 + 修复步骤 + 标签"""
    parts = [
        f"标题: {case.get('title', '')}",
        f"严重程度: {case.get('severity', '')}",
        f"受影响服务: {', '.join(case.get('affected_services', []))}",
        f"症状: {'; '.join(case.get('symptoms', []))}",
        f"根因: {case.get('root_cause', '')}",
        f"修复步骤: {' '.join(case.get('fix_steps', []))}",
        f"标签: {', '.join(case.get('tags', []))}",
    ]
    return "\n".join(parts)

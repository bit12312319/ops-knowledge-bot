"""修复 knowledge_base 重复案例 ID —— 为重复 id 重新分配唯一编号（1001+）。

用法:
    python debug/fix_case_ids.py            # 干跑：只打印会改什么，不改文件
    python debug/fix_case_ids.py --apply    # 真改：更新 JSON 里的 id 字段
"""

import json
import re
import sys
from pathlib import Path
from collections import Counter, defaultdict

KB_DIR = Path(__file__).resolve().parent.parent / "backend" / "data" / "knowledge_base"


def load_all():
    files = sorted(KB_DIR.glob("*.json"))
    return [(f, json.load(open(f, encoding="utf-8"))) for f in files]


def main():
    apply = "--apply" in sys.argv
    data = load_all()

    by_id = defaultdict(list)
    for f, d in data:
        by_id[d.get("id", f.stem)].append(f.name)

    dups = {k: v for k, v in by_id.items() if len(v) > 1}
    if not dups:
        print("没有重复 ID，无需修复")
        return

    print(f"发现 {len(dups)} 组重复 ID，涉及 {sum(len(v) for v in dups.values())} 个文件")
    print(f"模式: {'真实修改' if apply else '干跑（不加 --apply 不会改文件）'}\n")

    used_nums = set()
    for _, d in data:
        m = re.match(r"case-(\d+)", d.get("id", ""))
        if m:
            used_nums.add(int(m.group(1)))

    next_num = 1001
    fixed = 0
    for old_id, names in sorted(dups.items()):
        keep_name, *rest = sorted(names)  # 保留文件名排序最靠前的那条
        for name in rest:
            while next_num in used_nums:
                next_num += 1
            new_id = f"case-{next_num}"
            used_nums.add(next_num)
            print(f"  [{old_id}] 保留 {keep_name}")
            print(f"       {name}  ->  id: {new_id}")
            if apply:
                path = KB_DIR / name
                d = json.load(open(path, encoding="utf-8"))
                d["id"] = new_id
                with open(path, "w", encoding="utf-8") as f:
                    json.dump(d, f, ensure_ascii=False, indent=2)
            fixed += 1
            next_num += 1

    print(f"\n{'已修复' if apply else '将修复'} {fixed} 个文件")

    # 验证（apply 后才有意义）
    if apply:
        ids = [d.get("id", f.stem) for f, d in load_all()]
        dups_after = [k for k, v in Counter(ids).items() if v > 1]
        print(f"验证：总文件 {len(ids)}，唯一 ID {len(set(ids))}，剩余重复 {len(dups_after)}")
        if dups_after:
            print(f"  ⚠️ 仍重复: {dups_after[:10]}")


if __name__ == "__main__":
    main()

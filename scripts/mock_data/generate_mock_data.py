"""向 Loki 和 Jaeger 生成并推送模拟数据的 CLI 入口。

用法:
    python -m scripts.mock_data.generate_mock_data --case 001
    python -m scripts.mock_data.generate_mock_data --case all
    python -m scripts.mock_data.generate_mock_data --case 001,002,015
"""

import argparse
from scripts.mock_data.loki_pusher import push_logs
from scripts.mock_data.jaeger_pusher import push_trace
from scripts.mock_data.case_generators import GENERATORS


def push_case(case_id: str) -> None:
    """生成并推送单个案例的全部数据。"""
    if case_id not in GENERATORS:
        print(f"[跳过] 案例 {case_id}: 未定义生成器")
        return

    print(f"\n{'='*50}")
    print(f"正在生成案例 case_{case_id} 的数据")
    print(f"{'='*50}")

    data = GENERATORS[case_id]()

    # 推送日志
    for app, lines in data["logs"]:
        ok = push_logs(app, lines)
        status = "成功" if ok else "失败"
        print(f"  [日志] {app}: {len(lines)} 行 -> {status}")

    # 推送链路
    for service_name, spans in data["traces"]:
        ok = push_trace(service_name, spans)
        status = "成功" if ok else "失败"
        print(f"  [链路] {service_name}: {len(spans)} 个 span -> {status}")

    print(f"案例 {case_id} 完成。")


def main():
    parser = argparse.ArgumentParser(description="向 Loki 和 Jaeger 推送模拟数据")
    parser.add_argument(
        "--case",
        default="all",
        help="要生成的案例 ID: 001, 002, 015, all, 或逗号分隔",
    )
    args = parser.parse_args()

    if args.case == "all":
        case_ids = list(GENERATORS.keys())
    else:
        case_ids = [c.strip() for c in args.case.split(",") if c.strip()]

    for case_id in case_ids:
        push_case(case_id)

    print(f"\n完成。已生成 {len(case_ids)} 个案例的数据。")
    print("在 Jaeger UI 中验证: http://localhost:16686")
    print("在 Loki 中验证: http://localhost:3100")


if __name__ == "__main__":
    main()

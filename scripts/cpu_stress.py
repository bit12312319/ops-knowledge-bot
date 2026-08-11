"""
CPU 压测脚本 —— 给 Prometheus 制造真实的 CPU 飙升信号

Demo 用途：本机 CPU 打满 → node-exporter 采集 → Prometheus 记录飙升曲线，
然后在 Web 前端提问"为什么 CPU 突然飙升"，
Worker 1 (Metrics Agent) 即可从真实指标中发现异常拐点。

用法：
    python scripts/cpu_stress.py      # 所有核心满载，按 Ctrl+C 停止
"""
import multiprocessing
import time


def burn_cpu():
    """无限循环，烧 CPU"""
    while True:
        pass


if __name__ == "__main__":
    cores = multiprocessing.cpu_count()
    print(f"你的 CPU 有 {cores} 个核心")
    print("开始让 CPU 满载...")
    print("按 Ctrl+C 停止\n")

    processes = []
    for i in range(cores):
        p = multiprocessing.Process(target=burn_cpu, daemon=True)
        p.start()
        processes.append(p)
        print(f"  已启动核心 {i + 1}/{cores}")

    print(f"\n✅ 全部 {cores} 个核心已满载，CPU 使用率应该 90%+")
    print("现在可以去 Prometheus 查看指标了: http://localhost:9090\n")

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        print("\n⏹️  正在停止...")
        for p in processes:
            p.terminate()
        print("✅ 已停止，CPU 会恢复正常")
8
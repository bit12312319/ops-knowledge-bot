"""异常检测层离线评测 —— 注入已知异常段，测检出率/误报/窗口偏差。

用法: python debug/eval_anomaly_detection.py

数据是确定性的（sin 噪声，无随机种子依赖），任何机器可复现。
产出三个指标，回填简历 bullet4 时用这里的真值，禁止编数。
"""
import math
import pathlib
import sys

# 以脚本方式运行（python debug/xxx.py）时 sys.path[0] 是 debug/，需补仓库根
_ROOT = pathlib.Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from backend.tools.anomaly_detection import detect_segments  # noqa: E402

N_TRIALS = 20          # 注入异常的样本数
N_NORMAL = 10          # 纯正常对照样本数
SERIES_LEN = 120       # 每样本采样点数
EPISODE_LEN = 12       # 异常持续采样点数
EPISODE_MAG = 15.0     # 异常幅度（相对基线 2.0 的大阶跃）
TOL = 2                # 检出 start 距真实 onset 的容差（采样点）


def _series(onset: int | None) -> list:
    """基线 2.0 + 小幅 sin 噪声；onset 非空时注入 EPISODE_LEN 点的大偏离。"""
    vals = []
    for i in range(SERIES_LEN):
        v = 2.0 + 0.15 * math.sin(i * 0.7)
        if onset is not None and onset <= i < onset + EPISODE_LEN:
            v += EPISODE_MAG
        vals.append(v)
    return vals


def main() -> None:
    # 每个 trial 是独立序列、只注入一段，onset 落在序列中部，互不影响
    onsets = [20 + i * 3 for i in range(N_TRIALS)]  # 20..77，+EPISODE_LEN=12 < 120
    hit = 0
    devs = []
    both_edges = 0   # 起点(onset)与终点(onset+EPISODE_LEN 回落)都被检出的样本数
    fp_normal = 0    # 纯正常序列上的误报段

    for onset in onsets:
        segs = detect_segments(_series(onset))
        matched = [s for s in segs if onset - TOL <= s["start"] <= onset + TOL]
        if matched:
            hit += 1
            devs.append(min(abs(s["start"] - onset) for s in matched))
        # 起点段之外，若还有一段落在回落点附近 → 终点边界也被检出
        if matched and any(
            onset + EPISODE_LEN - TOL <= s["start"] <= onset + EPISODE_LEN + TOL
            for s in segs if s not in matched
        ):
            both_edges += 1

    for _ in range(N_NORMAL):
        fp_normal += len(detect_segments(_series(None)))

    recall = hit / N_TRIALS
    mean_dev = (sum(devs) / len(devs)) if devs else float("nan")
    print(f"注入异常样本: {N_TRIALS}  检出: {hit}  检出率: {recall:.0%}")
    print(f"窗口偏差均值(采样点): {mean_dev:.2f}  (容差 {TOL})")
    print(f"纯正常序列误报: {fp_normal} / {N_NORMAL} 段")
    print(f"同时检出'开始+恢复'两边界: {both_edges} / {N_TRIALS}")


if __name__ == "__main__":
    main()

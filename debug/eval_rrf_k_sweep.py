r"""
RRF k 值扫描评估：同一批测试用例，在不同 rrf_k 下对比检索质量。

用法：.venv\Scripts\python.exe debug\eval_rrf_k_sweep.py
原理：与 eval_rag.py 共用同一批测试用例与指标计算，只改 rrf_k。
"""

import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from backend.config import settings
from backend.rag.retrieval_pipeline import (
    RetrievalConfig,
    RetrievalMode,
    RetrievalPipeline,
)
from backend.rag.bm25_retriever import BM25Retriever
from backend.tools.chroma_tool import get_client, get_embedding_function

# ── 与 eval_rag.py 完全相同的测试用例 ──────────────────────
TEST_CASES = [
    {"query": "支付服务内存溢出，频繁 Full GC，接口超时",
     "expect": "case-066", "relevant": {"case-066": 2, "case-001": 1, "case-007": 1}},
    {"query": "Redis 缓存同时过期，数据库被打垮",
     "expect": "case-005", "relevant": {"case-005": 2, "case-033": 1, "case-086": 1}},
    {"query": "下单时数据库报死锁错误，接口偶发超时",
     "expect": "case-008", "relevant": {"case-008": 2, "case-029": 1}},
    {"query": "报表查询很慢，导致主从同步延迟了几百秒",
     "expect": "case-015", "relevant": {"case-015": 2, "case-057": 1}},
    {"query": "服务器 CPU 突然飙升到 90% 以上",
     "expect": "case-002", "relevant": {"case-002": 2, "case-023": 1, "case-038": 1}},
    {"query": "数据库连接池被耗尽，所有请求都在等连接",
     "expect": "case-004", "relevant": {"case-004": 2, "case-030": 1, "case-097": 1}},
    {"query": "Nginx 一直返回 502 Bad Gateway",
     "expect": "case-006", "relevant": {"case-006": 2, "case-062": 1}},
    {"query": "用户画像功能导致内存泄漏，最终 OOM",
     "expect": "case-007", "relevant": {"case-007": 2, "case-001": 1, "case-067": 1}},
    {"query": "RabbitMQ 消息队列积压了几十万条，消费者停了",
     "expect": "case-013", "relevant": {"case-013": 2, "case-083": 1}},
    {"query": "Kubernetes Pod 频繁重启，被 OOMKilled 了",
     "expect": "case-014", "relevant": {"case-014": 2, "case-087": 1, "case-037": 1}},
]

RFF_K_VALUES = [5, 10, 20, 30, 60, 100]
TOP_K = 10  # NDCG@10


def run_with_k(k_val: int) -> dict:
    settings.RETRIEVAL_MODE = "hybrid"
    client = get_client()
    ef = get_embedding_function()
    if ef is None:
        raise RuntimeError("嵌入模型不可用")
    collection = client.get_collection("ops_history", embedding_function=ef)

    all_data = collection.get()
    bm25 = BM25Retriever(documents=all_data["documents"], ids=all_data["ids"])

    def dense_search(q: str, k: int):
        results = collection.query(query_texts=[q], n_results=k)
        items = []
        for i in range(len(results["ids"][0])):
            dist = results.get("distances", [[1]])[0][i]
            items.append({
                "id": results["ids"][0][i],
                "score": round(1.0 - dist, 4),
                "content": results["documents"][0][i],
            })
        return items

    config = RetrievalConfig(mode=RetrievalMode.HYBRID, rrf_k=k_val)
    pipeline = RetrievalPipeline(
        sparse_retriever=bm25, dense_retriever=dense_search, config=config,
    )

    total_time = 0.0
    cases = []
    for tc in TEST_CASES:
        query, expect = tc["query"], tc["expect"]
        relevant = tc.get("relevant", {expect: 2})
        t0 = time.perf_counter()
        hits = pipeline.search(query, top_k=TOP_K)
        elapsed = time.perf_counter() - t0
        total_time += elapsed

        hit_ids = [h["id"] for h in hits]
        hit_positions = [idx + 1 for idx, hid in enumerate(hit_ids) if hid == expect]
        first_position = min(hit_positions) if hit_positions else None

        dcg = 0.0
        idcg = 0.0
        ideal = sorted(relevant.values(), reverse=True)[:TOP_K]
        for idx, hid in enumerate(hit_ids[:TOP_K]):
            dcg += relevant.get(hid, 0) / (idx + 2)
        for idx, rel in enumerate(ideal):
            idcg += rel / (idx + 2)
        ndcg = dcg / idcg if idcg > 0 else 0.0

        cases.append({
            "hit": first_position is not None,
            "first_position": first_position,
            "ndcg_10": ndcg,
        })

    total = len(cases)
    hits = sum(1 for c in cases if c["hit"])
    mrr = sum(1.0 / c["first_position"] for c in cases if c["first_position"]) / total
    recall_at_5 = sum(
        1 for c in cases if c["first_position"] and c["first_position"] <= 5
    ) / total
    recall_at_10 = hits / total
    ndcg_avg = sum(c["ndcg_10"] for c in cases) / total

    return {
        "k": k_val,
        "hit_rate": hits / total * 100,
        "mrr": mrr,
        "recall_at_5": recall_at_5 * 100,
        "recall_at_10": recall_at_10 * 100,
        "ndcg_10": ndcg_avg,
        "avg_latency_ms": total_time / total * 1000,
    }


if __name__ == "__main__":
    print(f"RRF k 值扫描（{len(TEST_CASES)} 个测试用例，mode=hybrid）\n")
    rows = []
    for k_val in RFF_K_VALUES:
        r = run_with_k(k_val)
        rows.append(r)
        print(
            f"  k={k_val:<4} 命中率={r['hit_rate']:.1f}%  "
            f"MRR={r['mrr']:.3f}  Recall@5={r['recall_at_5']:.1f}%  "
            f"Recall@10={r['recall_at_10']:.1f}%  NDCG@10={r['ndcg_10']:.3f}  "
            f"延迟={r['avg_latency_ms']:.0f}ms"
        )

    print("\n┌──────┬────────┬───────┬──────────┬───────────┬─────────┐")
    print("│  k   │ 命中率 │  MRR  │ Recall@5 │ Recall@10 │ NDCG@10 │")
    print("├──────┼────────┼───────┼──────────┼───────────┼─────────┤")
    for r in rows:
        print(
            f"│ {r['k']:<4} │ {r['hit_rate']:>5.1f}% │ {r['mrr']:>5.3f} │ "
            f"{r['recall_at_5']:>7.1f}% │ {r['recall_at_10']:>8.1f}% │ {r['ndcg_10']:>7.3f} │"
        )
    print("└──────┴────────┴───────┴──────────┴───────────┴─────────┘")

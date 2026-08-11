"""
RAG 检索质量评估脚本

跑 10 个测试问题，输出每个问题的检索结果 + 整体指标。
用法：.venv\Scripts\python.exe debug\eval_rag.py
"""

import sys
import time
import json
from pathlib import Path

# hack path + UTF-8
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# ── 测试用例 ──────────────────────────────────────────────
# 每个测试：{ query: 用户提问, relevant: {案例ID: 相关度} }
# 相关度：2=最相关（该案例正是此问题的答案），1=部分相关（有参考价值）
# NDCG 用它计算，只有 expect 会用于 Recall/MRR 判定
TEST_CASES = [
    {
        "query": "支付服务内存溢出，频繁 Full GC，接口超时",
        "expect": "case-001",
        "relevant": {"case-001": 2, "case-007": 1, "case-021": 1}
    },
    {
        "query": "Redis 缓存同时过期，数据库被打垮",
        "expect": "case-005",
        "relevant": {"case-005": 2, "case-033": 1, "case-086": 1}
    },
    {
        "query": "下单时数据库报死锁错误，接口偶发超时",
        "expect": "case-008",
        "relevant": {"case-008": 2, "case-029": 1}
    },
    {
        "query": "报表查询很慢，导致主从同步延迟了几百秒",
        "expect": "case-015",
        "relevant": {"case-015": 2, "case-057": 1}
    },
    {
        "query": "服务器 CPU 突然飙升到 90% 以上",
        "expect": "case-002",
        "relevant": {"case-002": 2, "case-023": 1, "case-038": 1}
    },
    {
        "query": "数据库连接池被耗尽，所有请求都在等连接",
        "expect": "case-004",
        "relevant": {"case-004": 2, "case-030": 1, "case-097": 1}
    },
    {
        "query": "Nginx 一直返回 502 Bad Gateway",
        "expect": "case-006",
        "relevant": {"case-006": 2, "case-062": 1}
    },
    {
        "query": "用户画像功能导致内存泄漏，最终 OOM",
        "expect": "case-007",
        "relevant": {"case-007": 2, "case-001": 1, "case-067": 1}
    },
    {
        "query": "RabbitMQ 消息队列积压了几十万条，消费者停了",
        "expect": "case-013",
        "relevant": {"case-013": 2, "case-083": 1}
    },
    {
        "query": "Kubernetes Pod 频繁重启，被 OOMKilled 了",
        "expect": "case-014",
        "relevant": {"case-014": 2, "case-087": 1, "case-037": 1}
    }
]


def run_eval(mode: str = "hybrid"):
    """运行评估，返回报告 dict"""
    from backend.config import settings
    from backend.rag.retrieval_pipeline import RetrievalConfig, RetrievalMode
    from backend.rag.bm25_retriever import BM25Retriever
    from backend.tools.chroma_tool import get_client, get_embedding_function

    print(f"\n{'='*60}")
    print(f"  RAG 检索质量评估")
    print(f"  检索模式: {mode}  |  测试用例: {len(TEST_CASES)} 个")
    print(f"{'='*60}")

    # 强制设置检索模式
    settings.RETRIEVAL_MODE = mode

    # 获取 Collection
    client = get_client()
    ef = get_embedding_function()
    if ef is None:
        print("  ❌ 嵌入模型不可用，无法运行评估")
        return None

    try:
        collection = client.get_collection("ops_history", embedding_function=ef)
    except Exception:
        print("  ❌ 知识库集合不存在，请先运行 python -m backend.rag.vector_store")
        return None

    doc_count = collection.count()
    if doc_count == 0:
        print("  ❌ 知识库为空")
        return None

    print(f"  知识库文档数: {doc_count}")

    # 构建 BM25 索引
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

    # 构建 Pipeline
    config = RetrievalConfig.from_mode(mode)
    reranker = None
    if config.mode == RetrievalMode.HYBRID_RERANK:
        try:
            from backend.rag.reranker import BGEReranker
            reranker = BGEReranker()
        except Exception:
            config.mode = RetrievalMode.HYBRID

    from backend.rag.retrieval_pipeline import RetrievalPipeline
    pipeline = RetrievalPipeline(
        sparse_retriever=bm25,
        dense_retriever=dense_search,
        reranker=reranker,
        config=config,
    )

    # 跑测试
    results = []
    total_time = 0
    TOP_K = 10  # NDCG@10

    for i, tc in enumerate(TEST_CASES, 1):
        query = tc["query"]
        expect = tc["expect"]
        relevant = tc.get("relevant", {expect: 2})

        t0 = time.perf_counter()
        hits = pipeline.search(query, top_k=TOP_K)
        elapsed = time.perf_counter() - t0
        total_time += elapsed

        # 分析命中情况
        hit_ids = [h["id"] for h in hits]
        hit_positions = [idx + 1 for idx, hid in enumerate(hit_ids) if hid == expect]
        top1 = hit_ids[0] if hit_ids else None
        hit = len(hit_positions) > 0
        first_position = min(hit_positions) if hit_positions else None

        # NDCG@10
        dcg = 0.0
        idcg = 0.0
        ideal = sorted(relevant.values(), reverse=True)[:TOP_K]
        for idx, hid in enumerate(hit_ids[:TOP_K]):
            rel = relevant.get(hid, 0)
            dcg += rel / (idx + 2)  # log2(idx+2)
        for idx, rel in enumerate(ideal):
            idcg += rel / (idx + 2)
        ndcg = dcg / idcg if idcg > 0 else 0.0

        results.append({
            "query": query,
            "expect": expect,
            "hit": hit,
            "top1": top1,
            "top10": hit_ids,
            "first_position": first_position,
            "ndcg_10": round(ndcg, 3),
            "latency_ms": round(elapsed * 1000, 1),
        })

        # 打印单条结果
        status = "PASS" if hit else "FAIL"
        pos_str = f"排名#{first_position}" if first_position else "未命中"
        print(f"\n  [{status}] Q{i}: {query[:50]}...")
        print(f"        期望: {expect} → Top10: {hit_ids} → {pos_str}  NDCG={ndcg:.3f}  |  {elapsed*1000:.0f}ms")

    # ── 统计指标 ──────────────────────────────────────────
    hits = sum(1 for r in results if r["hit"])
    total = len(results)
    avg_latency = total_time / total * 1000

    # MRR (Mean Reciprocal Rank)：期望案例的排位倒数均值
    mrr = 0.0
    for r in results:
        if r["first_position"]:
            mrr += 1.0 / r["first_position"]
    mrr /= total

    # Recall@5 / Recall@10：期望案例是否出现在 Top5/Top10
    recall_at_5 = sum(
        1 for r in results if r["first_position"] and r["first_position"] <= 5
    ) / total
    recall_at_10 = hits / total

    # NDCG@10：排序整体质量（考虑相关度分级）
    ndcg_avg = sum(r["ndcg_10"] for r in results) / total

    print(f"\n{'='*60}")
    print(f"  📊 评估结果汇总")
    print(f"{'='*60}")
    print(f"  检索模式:     {mode}")
    print(f"  测试用例数:   {total}")
    print(f"  命中数:       {hits}")
    print(f"  命中率:       {hits/total*100:.1f}%")
    print(f"  MRR:          {mrr:.3f}")
    print(f"  Recall@5:     {recall_at_5*100:.1f}%")
    print(f"  Recall@10:    {recall_at_10*100:.1f}%")
    print(f"  NDCG@10:      {ndcg_avg:.3f}")
    print(f"  平均延迟:     {avg_latency:.0f}ms")
    print(f"  最快/最慢:    {min(r['latency_ms'] for r in results):.0f}ms / {max(r['latency_ms'] for r in results):.0f}ms")
    print()

    return {
        "mode": mode,
        "total": total,
        "hits": hits,
        "hit_rate": round(hits / total * 100, 1),
        "mrr": round(mrr, 3),
        "recall_at_5": round(recall_at_5 * 100, 1),
        "recall_at_10": round(recall_at_10 * 100, 1),
        "ndcg_10": round(ndcg_avg, 3),
        "avg_latency_ms": round(avg_latency, 0),
        "details": results,
    }


if __name__ == "__main__":
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="hybrid", choices=["vector", "hybrid", "hybrid_rerank"])
    parser.add_argument("--rewrite", action="store_true", help="启用 Query Rewriting 后再检索")
    args = parser.parse_args()

    if args.rewrite:
        import asyncio
        from backend.agents.history_agent import HistoryAgent
        agent = HistoryAgent()
        for tc in TEST_CASES:
            rewritten = asyncio.run(agent._rewrite_query(tc["query"]))
            tc["query"] = rewritten
        print("Query Rewriting 已启用，10 个问题已改写\n")

    report = run_eval(mode=args.mode)
    if report:
        report["rewrite_enabled"] = args.rewrite
        out_path = Path(__file__).parent / "eval_report.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(f"  📄 报告已保存: {out_path}")

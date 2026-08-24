"""
RAG 检索质量评估脚本

从 eval_testset.json 加载测试集，输出每个问题的检索结果 + 整体指标。
默认混合主路径（hybrid）；可用 --mode 切换 vector / hybrid_rerank。
用法:
    python debug/eval_rag.py
    python debug/eval_rag.py --mode hybrid_rerank --top-k 10
"""

import sys
import time
import json
import argparse
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

TESTSET_PATH = Path(__file__).parent / "eval_testset.json"


def load_testset() -> list[dict]:
    """从 JSON 文件加载测试集"""
    with open(TESTSET_PATH, "r", encoding="utf-8") as f:
        data = json.load(f)
    for i, entry in enumerate(data):
        if "query" not in entry or "expect" not in entry:
            raise ValueError(f"测试集第 {i} 条缺少 query 或 expect 字段")
        entry.setdefault("relevant", {entry["expect"]: 2})
    return data


def run_eval(mode: str = "hybrid", top_k: int = 10):
    """运行评估，返回报告 dict"""
    from backend.config import settings
    from backend.rag.retrieval_pipeline import RetrievalConfig, RetrievalMode
    from backend.rag.bm25_retriever import BM25Retriever
    from backend.tools.chroma_tool import get_client, get_embedding_function

    test_cases = load_testset()

    print(f"\n{'='*60}")
    print(f"  RAG 检索质量评估")
    print(f"  检索模式: {mode}  |  测试用例: {len(test_cases)} 个  |  top_k: {top_k}")
    print(f"{'='*60}")

    settings.RETRIEVAL_MODE = mode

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

    config = RetrievalConfig.from_mode(mode)
    config.top_k = top_k
    reranker = None
    if config.mode == RetrievalMode.HYBRID_RERANK:
        try:
            from backend.rag.reranker import BGEReranker
            reranker = BGEReranker()
        except Exception:
            # 精排不可用 → 降级到混合（主路径）
            config.mode = RetrievalMode.HYBRID

    from backend.rag.retrieval_pipeline import RetrievalPipeline
    pipeline = RetrievalPipeline(
        sparse_retriever=bm25,
        dense_retriever=dense_search,
        reranker=reranker,
        config=config,
    )

    results = []
    total_time = 0

    for i, tc in enumerate(test_cases, 1):
        query = tc["query"]
        expect = tc["expect"]
        relevant = tc.get("relevant", {expect: 2})

        t0 = time.perf_counter()
        hits = pipeline.search(query, top_k=top_k)
        elapsed = time.perf_counter() - t0
        total_time += elapsed

        hit_ids = [h["id"] for h in hits]
        hit_positions = [idx + 1 for idx, hid in enumerate(hit_ids) if hid == expect]
        top1 = hit_ids[0] if hit_ids else None
        hit = len(hit_positions) > 0
        first_position = min(hit_positions) if hit_positions else None

        dcg = 0.0
        idcg = 0.0
        ideal = sorted(relevant.values(), reverse=True)[:top_k]
        for idx, hid in enumerate(hit_ids[:top_k]):
            rel = relevant.get(hid, 0)
            dcg += rel / (idx + 2)
        for idx, rel in enumerate(ideal):
            idcg += rel / (idx + 2)
        ndcg = dcg / idcg if idcg > 0 else 0.0

        results.append({
            "query": query,
            "expect": expect,
            "hit": hit,
            "top1": top1,
            "top_k_ids": hit_ids[:top_k],
            "first_position": first_position,
            "ndcg": round(ndcg, 3),
            "latency_ms": round(elapsed * 1000, 1),
        })

        status = "PASS" if hit else "FAIL"
        pos_str = f"排名#{first_position}" if first_position else "未命中"
        print(f"\n  [{status}] Q{i}: {query[:50]}...")
        print(f"        期望: {expect} → Top{top_k}: {hit_ids[:top_k]} → {pos_str}  NDCG={ndcg:.3f}  |  {elapsed*1000:.0f}ms")

    hits_count = sum(1 for r in results if r["hit"])
    total = len(results)
    avg_latency = total_time / total * 1000

    mrr = 0.0
    for r in results:
        if r["first_position"]:
            mrr += 1.0 / r["first_position"]
    mrr /= total

    recall_at_5 = sum(
        1 for r in results if r["first_position"] and r["first_position"] <= 5
    ) / total
    recall_at_k = hits_count / total

    ndcg_avg = sum(r["ndcg"] for r in results) / total

    print(f"\n{'='*60}")
    print(f"  📊 评估结果汇总")
    print(f"{'='*60}")
    print(f"  检索模式:     {mode}")
    print(f"  测试用例数:   {total}")
    print(f"  命中数:       {hits_count}")
    print(f"  命中率:       {hits_count/total*100:.1f}%")
    print(f"  MRR:          {mrr:.3f}")
    print(f"  Recall@5:     {recall_at_5*100:.1f}%")
    print(f"  Recall@{top_k}:    {recall_at_k*100:.1f}%")
    print(f"  NDCG@{top_k}:    {ndcg_avg:.3f}")
    print(f"  平均延迟:     {avg_latency:.0f}ms")
    print(f"  最快/最慢:    {min(r['latency_ms'] for r in results):.0f}ms / {max(r['latency_ms'] for r in results):.0f}ms")

    failures = [r for r in results if not r["hit"]]
    if failures:
        print(f"\n  ❌ 未命中 ({len(failures)} 条):")
        for r in failures[:20]:
            print(f"     Q: {r['query'][:60]}")
            print(f"     期望: {r['expect']}  实际 Top3: {r['top_k_ids'][:3]}")
        if len(failures) > 20:
            print(f"     ... 还有 {len(failures) - 20} 条未显示")
    print()

    return {
        "mode": mode,
        "top_k": top_k,
        "total": total,
        "hits": hits_count,
        "hit_rate": round(hits_count / total * 100, 1),
        "mrr": round(mrr, 3),
        "recall_at_5": round(recall_at_5 * 100, 1),
        "recall_at_k": round(recall_at_k * 100, 1),
        "ndcg": round(ndcg_avg, 3),
        "avg_latency_ms": round(avg_latency, 0),
        "details": results,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="RAG 检索质量评估")
    parser.add_argument("--mode", default="hybrid", choices=["vector", "hybrid", "hybrid_rerank"])
    parser.add_argument("--top-k", type=int, default=10, help="评估的 top-K 值 (默认 10)")
    parser.add_argument("--rewrite", action="store_true", help="启用 Query Rewriting 后再检索")
    args = parser.parse_args()

    test_cases = load_testset()

    if args.rewrite:
        import asyncio
        from backend.agents.history_agent import HistoryAgent
        agent = HistoryAgent()
        for tc in test_cases:
            rewritten = asyncio.run(agent._rewrite_query(tc["query"]))
            tc["query"] = rewritten
        print(f"Query Rewriting 已启用，{len(test_cases)} 个问题已改写\n")

    report = run_eval(mode=args.mode, top_k=args.top_k)
    if report:
        report["rewrite_enabled"] = args.rewrite
        out_path = Path(__file__).parent / "eval_report.json"
        with open(out_path, "w", encoding="utf-8") as f:
            json.dump(report, f, ensure_ascii=False, indent=2)
        print(f"  📄 报告已保存: {out_path}")

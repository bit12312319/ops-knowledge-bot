"""GitHub 变更工具 —— 封装 GitHub API 查询与 Mock 数据"""

import httpx
from datetime import datetime, timedelta, timezone

from backend.config import settings

# Demo 场景预设的 GitHub 数据（当 GitHub API 不可用时降级使用）。
# 用相对时间 hours_ago（N 小时前），保证模拟数据始终落在最近的查询窗口内，
# 避免硬编码日期过期导致 count=0。
_MOCK_REPOS = {
    "payment-service": [
        {"sha": "a7f3b2c", "message": "fix: increase inventory check timeout to 30s", "author": "zhangwei", "hours_ago": 2},
        {"sha": "9e4d1a8", "message": "feat: add circuit breaker for inventory-service calls", "author": "zhangwei", "hours_ago": 6},
        {"sha": "5c2f6d0", "message": "chore: update FastPay SDK to v2.4.1", "author": "lintao", "hours_ago": 26},
    ],
    "inventory-service": [
        {"sha": "abc1234", "message": "refactor: 优化库存查询，改用全量加载到内存（疑似引发 OOM）", "author": "zhangsan", "hours_ago": 2},
        {"sha": "b8c3e2f", "message": "perf: add pagination to loadAllStock to avoid OOM", "author": "chenli", "hours_ago": 8},
        {"sha": "1a9d4e7", "message": "fix: increase JVM heap from 512m to 2g", "author": "chenli", "hours_ago": 30},
    ],
    "order-service": [
        {"sha": "3f7a1b9", "message": "fix: add index on orders.created_at for report queries", "author": "wangfang", "hours_ago": 4},
        {"sha": "d2e8c4f", "message": "refactor: switch to read-replica for analytics queries", "author": "wangfang", "hours_ago": 27},
    ],
    "gateway": [
        {"sha": "6a1f3c7", "message": "feat: add rate limiting for payment endpoints", "author": "zhangwei", "hours_ago": 5},
    ],
}


async def get_recent_commits(owner: str, repo: str, hours: int = 1) -> dict:
    """查询最近提交：GITHUB_MOCK_MODE=true 直接用 Mock 数据，否则先试 GitHub API 再降级 Mock"""
    since_dt = datetime.now(timezone.utc) - timedelta(hours=hours)
    since = since_dt.isoformat() + "Z"

    # 非模拟模式才尝试真实 GitHub API
    if not settings.GITHUB_MOCK_MODE:
        url = f"https://api.github.com/repos/{owner}/{repo}/commits"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, params={"since": since, "per_page": 30},
                                        headers={"Accept": "application/vnd.github+json"})
                resp.raise_for_status()
                commits = resp.json()
                return {
                    "owner": owner, "repo": repo, "since": since, "count": len(commits),
                    "commits": [
                        {"sha": c["sha"][:7], "message": c["commit"]["message"].split("\n")[0],
                         "author": c["commit"]["author"]["name"], "date": c["commit"]["author"]["date"]}
                        for c in commits[:10]
                    ],
                }
        except Exception:
            pass  # 落到 Mock

    # Mock 数据（模拟模式或 API 失败；按相对时间生成 date，保证在查询窗口内）
    if repo in _MOCK_REPOS:
        now = datetime.now(timezone.utc)
        mock = []
        for c in _MOCK_REPOS[repo]:
            date_dt = now - timedelta(hours=c["hours_ago"])
            if date_dt >= since_dt:
                mock.append({**c, "date": date_dt.isoformat()})
        return {
            "owner": owner, "repo": repo, "since": since, "count": len(mock),
            "commits": mock, "source": "mock",
        }
    return {"owner": owner, "repo": repo, "since": since, "count": 0, "commits": [],
            "hint": f"可用的 Mock 仓库: {list(_MOCK_REPOS.keys())}"}


async def get_recent_releases(owner: str, repo: str, count: int = 5) -> dict:
    """查询版本/发布记录：GITHUB_MOCK_MODE=true 返回 Mock，否则先试 API 再降级"""
    now = datetime.now(timezone.utc)

    if not settings.GITHUB_MOCK_MODE:
        url = f"https://api.github.com/repos/{owner}/{repo}/releases"
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                resp = await client.get(url, params={"per_page": count},
                                        headers={"Accept": "application/vnd.github+json"})
                resp.raise_for_status()
                releases = resp.json()
                return {
                    "owner": owner, "repo": repo, "count": len(releases),
                    "releases": [
                        {"tag": r["tag_name"], "name": r["name"], "date": r["published_at"],
                         "body": (r.get("body") or "")[:200]}
                        for r in releases
                    ],
                }
        except Exception:
            pass  # 落到 Mock

    # Mock：给已知仓库一条相对时间的发版记录
    if repo in _MOCK_REPOS:
        release = {
            "tag": f"v{now.year}.{now.month}.{now.day}",
            "name": f"{repo} release",
            "date": (now - timedelta(hours=3)).isoformat(),
            "body": "例行发版（模拟数据）",
        }
        return {"owner": owner, "repo": repo, "count": 1, "releases": [release], "source": "mock"}
    return {"owner": owner, "repo": repo, "count": 0, "releases": [],
            "hint": f"可用的 Mock 仓库: {list(_MOCK_REPOS.keys())}"}

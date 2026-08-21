"""P15 T-I1 行为验收:graph_stats(批1 G-P0)route to_thread 隔离 —— 慢端点不阻塞 /health。

同进程异步 ASGI 测试:注入慢 graph_stats(sleep 2s 返假数据,不碰 DB),并发打慢 /graph/graph-stats
+ /health,验证 /health 秒回(隔离生效);另含 to_thread vs 直接 sleep 的机制对照。
环境缺 httpx / RAG_INTERNAL_TOKEN 时自动 skip(不假失败)。手动跑:
    uv run --project modules/graph-rag python -m unittest tests.test_async_isolation_ti1
"""
import asyncio
import os
import time
import unittest

try:
    import httpx
    _HAS_HTTPX = True
except ImportError:  # pragma: no cover
    _HAS_HTTPX = False

_TOKEN = os.environ.get("RAG_INTERNAL_TOKEN", "")


@unittest.skipUnless(_HAS_HTTPX and _TOKEN, "需 httpx + RAG_INTERNAL_TOKEN")
class GraphStatsIsolationTI1Test(unittest.TestCase):
    def test_slow_graph_stats_does_not_block_health(self):
        res = asyncio.run(self._run_endpoint())
        self.assertEqual(res["slow_status"], 200)
        self.assertLess(
            res["health_under_load_max_ms"], 500,
            f"隔离失效:慢 graph-stats 跑着时 /health 被阻塞 {res['health_under_load_max_ms']:.0f}ms",
        )

    def test_mechanism_to_thread_yields_loop_vs_direct_sleep_blocks(self):
        res = asyncio.run(self._run_mechanism())
        self.assertGreater(res["blocked_tick_ms"], 1500, "对照:直接 time.sleep 应冻结 event loop")
        self.assertLess(res["iso_tick_ms"], 500, "对照:to_thread 应让出 event loop")

    async def _run_endpoint(self):
        import graph_rag.http.routes.search as search_mod

        orig = search_mod.graph_stats

        def slow(user):
            time.sleep(2.0)
            return {"entities": 0, "relations": 0, "sources": 0, "duplicate_candidates": []}

        search_mod.graph_stats = slow
        try:
            from graph_rag.http.main import app

            headers = {
                "x-ff-internal-token": _TOKEN,
                "x-ff-user-id": "ti1",
                "x-ff-username": "ti1",
                "x-ff-is-admin": "true",
            }
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                slow_task = asyncio.create_task(c.get("/graph/graph-stats", headers=headers))
                await asyncio.sleep(0.3)
                hl = []
                for _ in range(8):
                    t0 = time.monotonic()
                    await c.get("/health")
                    hl.append((time.monotonic() - t0) * 1000)
                    await asyncio.sleep(0.05)
                rs = await slow_task
                return {"slow_status": rs.status_code, "health_under_load_max_ms": max(hl)}
        finally:
            search_mod.graph_stats = orig

    async def _run_mechanism(self):
        async def probe(duration, out):
            last = time.monotonic()
            end = last + duration
            while time.monotonic() < end:
                await asyncio.sleep(0.05)
                now = time.monotonic()
                out.append((now - last) * 1000)
                last = now

        ob = []
        p = asyncio.create_task(probe(3.0, ob))
        await asyncio.sleep(0.4)
        time.sleep(2.0)  # 直接阻塞 event loop(= 未隔离 route 行为)
        await p
        oi = []
        p = asyncio.create_task(probe(3.0, oi))
        await asyncio.sleep(0.4)
        await asyncio.to_thread(time.sleep, 2.0)  # 线程池承接
        await p
        return {"blocked_tick_ms": max(ob), "iso_tick_ms": max(oi)}


if __name__ == "__main__":
    unittest.main()

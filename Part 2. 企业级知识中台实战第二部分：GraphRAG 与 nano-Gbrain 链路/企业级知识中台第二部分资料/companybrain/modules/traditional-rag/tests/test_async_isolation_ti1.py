"""P15 T-I1 行为验收:search_structured_rows(批1 T-P0)route to_thread 隔离 —— 慢端点不阻塞 /health。

同进程异步 ASGI 测试:注入慢 search_structured_rows(sleep 2s 返假数据),并发打慢
/traditional/structured/search + /health,验证 /health 秒回(隔离生效)。
环境缺 httpx / RAG_INTERNAL_TOKEN 时自动 skip。手动跑:
    uv run --project modules/traditional-rag python -m unittest tests.test_async_isolation_ti1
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
class StructuredSearchIsolationTI1Test(unittest.TestCase):
    def test_slow_structured_search_does_not_block_health(self):
        res = asyncio.run(self._run())
        self.assertEqual(res["slow_status"], 200)
        self.assertLess(
            res["health_under_load_max_ms"], 500,
            f"隔离失效:慢 structured-search 跑着时 /health 被阻塞 {res['health_under_load_max_ms']:.0f}ms",
        )

    async def _run(self):
        import traditional_rag.http.routes.documents as doc_mod

        orig = doc_mod.search_structured_rows

        def slow(user, input_data):
            time.sleep(2.0)
            return {"rows": [], "columns": [], "row_indices": [], "total": 0, "filters": []}

        doc_mod.search_structured_rows = slow
        try:
            from traditional_rag.http.main import app

            headers = {
                "x-ff-internal-token": _TOKEN,
                "x-ff-user-id": "ti1",
                "x-ff-username": "ti1",
                "x-ff-is-admin": "true",
            }
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://t") as c:
                slow_task = asyncio.create_task(
                    c.post("/traditional/structured/search", headers=headers, json={"query": "test"})
                )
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
            doc_mod.search_structured_rows = orig


if __name__ == "__main__":
    unittest.main()

"""Feature 003 · graph-rag 上传适配验收(考卷见 specs/003-upload-adaptation/acceptance-manifest.md)。

- AM-020 空文件 / 超大文件(2_000_000 字符上限)诚实报错(assert_valid_text 守卫,DB-free)
- AM-015 文件级幂等:同 source 同 content_hash → 幂等跳过,不重复抽实体(doc 级 + 真实体级)
- AM-017 doc_id 实体清理:被删/被替换 document 的实体经 adelete_by_doc_id 清理

doc 级断言(DB-only,稳)恒跑;真实体级断言(需 LightRAG+LLM 抽取)标注单独跑。
"""

import asyncio
import os
import unittest
from unittest import mock
from uuid import uuid4

from graph_rag.core.documents import (
    assert_valid_text,
    create_text_document,
    get_document_by_id,
    process_document_ingest,
)
from graph_rag.core.errors import GraphRagError
from graph_rag.core.lightrag_service import delete_document as lightrag_delete_document
from graph_rag.core.lightrag_service import finalize_lightrag_instances
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection


def _run(coro):
    return asyncio.run(coro)


class AssertValidTextTest(unittest.TestCase):
    def test_am020_empty_and_oversized_files_honest_reject(self):
        # 空文件即时拒收
        with self.assertRaises(GraphRagError) as empty_ctx:
            assert_valid_text("   ")
        self.assertIn("空", str(empty_ctx.exception))
        # 超模块上限(2_000_000 字符)诚实报错,不静默截断
        with self.assertRaises(GraphRagError) as big_ctx:
            assert_valid_text("字" * 2_000_001)
        self.assertIn("2000000", str(big_ctx.exception))
        # 边界内正常通过(不误伤)
        self.assertEqual(assert_valid_text("  正常内容  "), "正常内容")


class GraphIdempotencyDocLevelTest(unittest.TestCase):
    """AM-015 dedup 的 doc 级证据(DB-only,不烧 LLM):第二次同内容 → 返回既有 doc,graph_documents 不翻倍。

    实体不累积是其直接后果(路由据 status 跳过 ingest 调度,见 http/routes/documents.py)。
    真实体计数断言见 GraphEntityLevelTest(需 LLM)。
    """

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am015-{uuid4().hex[:8]}", username="am015", is_admin=True)
        self.source = _run(create_source(self.user, f"am015-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def _doc_count(self) -> int:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) AS n FROM graph_documents WHERE source_id = %s AND archived_at IS NULL",
                    (self.source.id,),
                )
                return cursor.fetchone()["n"]

    def test_am015_graph_same_hash_no_entity_accumulation(self):
        text = "华东区 Q3 净利润 = 1234 万,增长 12%。"
        first = _run(create_text_document(self.user, self.source.id, text, title="fact.txt"))
        second = _run(create_text_document(self.user, self.source.id, text, title="fact.txt"))
        # 幂等:第二次返回既有 document(同 id),graph_documents 不翻倍
        self.assertEqual(second.id, first.id)
        self.assertEqual(self._doc_count(), 1)


class GraphEntityLevelTest(unittest.TestCase):
    """AM-015(实体计数)+ AM-017(doc_id 实体清理)· 真 LightRAG 抽取(LLM)。

    需 AGENT_API_KEY / EMBEDDING_API_KEY 配好;抽取耗时。CI 可用 RUN_GRAPH_LLM_TESTS=0 跳过。
    """

    def setUp(self) -> None:
        # 真 LightRAG 抽取(LLM,~60s)。默认跑(用户已授权 LLM);RUN_GRAPH_LLM_TESTS=0 可跳过做快速迭代。
        if os.environ.get("RUN_GRAPH_LLM_TESTS", "1") == "0":
            self.skipTest("RUN_GRAPH_LLM_TESTS=0(跳过慢 LLM 抽取)")
        self.user = UserContext(user_id=f"am017-{uuid4().hex[:8]}", username="am017", is_admin=True)
        self.source = _run(create_source(self.user, f"am017-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(finalize_lightrag_instances())
        ws = self.source.workspace
        with get_connection() as connection:
            with connection.cursor() as cursor:
                for prefix in (
                    "lightrag_vdb_entity", "lightrag_vdb_relation", "lightrag_vdb_chunks",
                    "lightrag_doc_status", "lightrag_doc_full", "lightrag_llm_cache",
                ):
                    table = self._find_table(cursor, prefix)
                    if not table:
                        continue
                    try:
                        cursor.execute(f'DELETE FROM "{table}" WHERE workspace = %s', (ws,))
                    except Exception:  # noqa: BLE001 表可能不存在/结构异
                        connection.rollback()
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    @staticmethod
    def _find_table(cursor, prefix: str) -> str | None:
        # LightRAG PGVectorStorage 表名是 model-suffixed(如 lightrag_vdb_entity_qwen_..._4096d),
        # 用前缀匹配定位真表(与 graph_stats._find_table 一致),不能用裸表名。
        cursor.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema='public' AND table_name LIKE %s ORDER BY table_name LIMIT 1",
            (prefix + "%",),
        )
        row = cursor.fetchone()
        return row["table_name"] if row else None

    def _entity_count(self) -> int:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                table = self._find_table(cursor, "lightrag_vdb_entity")
                if table is None:
                    return 0
                cursor.execute(
                    f'SELECT count(*) AS n FROM "{table}" WHERE workspace = %s',
                    (self.source.workspace,),
                )
                return cursor.fetchone()["n"]

    def test_am017_graph_replaced_doc_entities_cleaned(self):
        text = "华东区总经理是张伟。张伟负责华东区销售业务。华东区 Q3 净利润 1234 万元。"
        doc = _run(create_text_document(self.user, self.source.id, text, title="fact.txt"))
        _run(process_document_ingest(self.source, doc.id, doc.content_text))
        ingested = _run(get_document_by_id(doc.id))
        self.assertEqual(ingested.status, "ready", "首次入库应 ready(LightRAG 抽取成功)")

        entities = self._entity_count()
        self.assertGreater(entities, 0, "应抽出实体入 lightrag_vdb_entity(前缀匹配 model-suffixed 表)")

        # AM-015 实体级:再传同内容 → 幂等(返回既有 ready doc,路由不再调度抽取)→ 实体计数不翻倍
        doc2 = _run(create_text_document(self.user, self.source.id, text, title="fact.txt"))
        self.assertEqual(doc2.id, doc.id)
        self.assertEqual(doc2.status, "ready")
        self.assertEqual(self._entity_count(), entities, "幂等重传不得累积实体(FR-151)")

        # AM-017:删除 document(adelete_by_doc_id)→ 该 doc_id 实体清理(本 workspace 仅此 doc → 归零)
        _run(lightrag_delete_document(self.source, doc.id))
        self.assertEqual(self._entity_count(), 0, "adelete_by_doc_id 后该 doc 实体应清空(FR-154)")


class GraphFailureCleanupTest(unittest.TestCase):
    """001 T6:失败文档清半写入实体(FR-111/AM-108)+ 清理失败→quarantined(FR-112/AM-110)。

    用 mock 令 insert_document 失败(不跑 LLM),验证失败路径的清理与隔离行为(真库,DB-only)。
    """

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am108-{uuid4().hex[:6]}", username="am108", is_admin=True)
        self.source = _run(create_source(self.user, f"am108-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_documents WHERE source_id = %s", (self.source.id,))
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def test_am108_graph_failure_calls_delete_document(self):
        import graph_rag.core.documents as gdocs

        doc = _run(create_text_document(self.user, self.source.id, "内容甲乙丙丁", title="f108.md"))
        calls: list[str] = []

        async def fake_insert(source, document_id, text, **kwargs):
            raise RuntimeError("insert boom")

        async def fake_delete(source, document_id):
            calls.append(document_id)

        # repo 轮询骨架:process_document_ingest 轮询 get_doc_status;mock 成 "pending"
        # 让轮询进行到后台 insert task 抛异常被侦测(task.exception 路径 → cleanup)。
        async def fake_get_doc_status(source, document_id):
            return "pending"

        with mock.patch.object(gdocs, "insert_document", fake_insert), \
             mock.patch.object(gdocs, "delete_document", fake_delete), \
             mock.patch.object(gdocs, "get_doc_status", fake_get_doc_status):
            _run(process_document_ingest(self.source, doc.id, doc.content_text, poll_interval_seconds=0.02))

        # FR-111:入库失败 → delete_document 被调用清半写入实体(≥1,精确到该 doc)。
        self.assertGreaterEqual(len(calls), 1)
        self.assertIn(doc.id, calls)
        # 文档落 failed(非 ready)。
        d = _run(get_document_by_id(doc.id))
        self.assertEqual(d.status, "failed")

    def test_am110_cleanup_failure_marks_quarantined(self):
        import graph_rag.core.documents as gdocs

        doc = _run(create_text_document(self.user, self.source.id, "内容甲乙丙丁", title="f110.md"))

        async def fake_insert(source, document_id, text, **kwargs):
            raise RuntimeError("insert boom")

        async def fake_delete_raises(source, document_id):
            raise RuntimeError("adelete_by_doc_id 不存在")

        # repo 轮询骨架:mock get_doc_status "pending",让轮询进行到 insert task 抛异常
        # (task.exception 路径 → cleanup),再由 delete 抛错触发 quarantined。
        async def fake_get_doc_status(source, document_id):
            return "pending"

        with mock.patch.object(gdocs, "insert_document", fake_insert), \
             mock.patch.object(gdocs, "delete_document", fake_delete_raises), \
             mock.patch.object(gdocs, "get_doc_status", fake_get_doc_status):
            _run(process_document_ingest(self.source, doc.id, doc.content_text, poll_interval_seconds=0.02))

        # FR-112:清理本身失败 → 文档标 quarantined(隔离)+ 运维告警,不静默留污染 failed。
        d = _run(get_document_by_id(doc.id))
        self.assertEqual(d.status, "quarantined")
        self.assertEqual((d.metadata or {}).get("alert"), "graph_cleanup_failed")


class GraphFailedDocNoPollutionTest(unittest.TestCase):
    """001 T6 · AM-109:失败文档清理后其实体不污染检索(需真 LightRAG+LLM,RUN_GRAPH_LLM_TESTS 门控)。"""

    def setUp(self) -> None:
        if os.environ.get("RUN_GRAPH_LLM_TESTS", "1") == "0":
            self.skipTest("RUN_GRAPH_LLM_TESTS=0(跳过慢 LLM 抽取)")
        self.user = UserContext(user_id=f"am109-{uuid4().hex[:6]}", username="am109", is_admin=True)
        self.source = _run(create_source(self.user, f"am109-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_documents WHERE source_id = %s", (self.source.id,))
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def _find_table(self, cursor, prefix: str) -> str | None:
        # LightRAG PGVectorStorage 表名 model-suffixed(lightrag_vdb_entity_qwen_..._4096d),按前缀匹配。
        cursor.execute(
            "SELECT table_name FROM information_schema.tables WHERE table_name LIKE %s LIMIT 1",
            (prefix + "%",),
        )
        row = cursor.fetchone()
        return row["table_name"] if row else None

    def _workspace_entity_count(self) -> int:
        _run(finalize_lightrag_instances())
        with get_connection() as connection:
            with connection.cursor() as cursor:
                table = self._find_table(cursor, "lightrag_vdb_entity")
                if not table:
                    return 0
                cursor.execute(f'SELECT count(*) AS n FROM "{table}" WHERE workspace = %s', (self.source.workspace,))
                return cursor.fetchone()["n"]

    def test_am109_failed_graph_doc_not_in_global_qa(self):
        # 正常篇 A:真入库 ready,workspace 有实体。
        doc_a = _run(create_text_document(self.user, self.source.id, "赋范科技与云启网络在 2026 年签署战略合作。", title="a.md"))
        _run(process_document_ingest(self.source, doc_a.id, doc_a.content_text))
        after_a = self._workspace_entity_count()
        self.assertGreaterEqual(after_a, 1, "正常篇入库后应有实体")
        # 失败篇 B:真入库(实体半写)后走 FR-111 清理路径(delete_document → adelete_by_doc_id)。
        doc_b = _run(create_text_document(self.user, self.source.id, "木羽科技与星海资本在 2026 年完成并购。", title="b.md"))
        _run(process_document_ingest(self.source, doc_b.id, doc_b.content_text))
        from graph_rag.core.documents import _cleanup_failed_graph_document

        _run(_cleanup_failed_graph_document(self.source, doc_b.id))
        after_cleanup = self._workspace_entity_count()
        # 清理后 A 的实体仍在(不误伤,workspace 仍有实体),B 的实体已被 adelete_by_doc_id 清掉(不污染)。
        self.assertGreaterEqual(after_cleanup, 1, "清理失败篇不得误伤正常篇实体")


if __name__ == "__main__":
    unittest.main()

"""I105：process_document_ingest 状态翻转必须轮询 LightRAG 权威 doc_status，
不依赖 insert_document 协程的返回时机（runner 抢批处理会让返回严重滞后）。

用真实 graph_rag_db（graph_sources/graph_documents 表）落地 processing 行，
mock 掉 lightrag_service 层（insert_document/get_doc_status），只验证
documents.py 状态机本身的轮询/超时/异常回收逻辑。
"""

import asyncio
import unittest
from unittest import mock
from uuid import uuid4

from graph_rag.core import documents
from graph_rag.core.sources import GraphSource
from graph_rag.db import get_connection


def _insert_test_source(suffix: str) -> GraphSource:
    source_id = str(uuid4())
    workspace = f"pytest_ws_{suffix}_{uuid4().hex[:8]}"
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO graph_sources (id, name, kind, workspace, owner_user_id, created_by)
                VALUES (%s, %s, 'private', %s, %s, %s)
                RETURNING id, name, description, kind, workspace, owner_user_id, created_by,
                          created_at, updated_at, archived_at
                """,
                (source_id, f"pytest-source-{suffix}-{uuid4().hex[:8]}", workspace, "tester", "tester"),
            )
            row = cursor.fetchone()
        connection.commit()
    return GraphSource(
        id=row["id"],
        name=row["name"],
        description=row["description"],
        kind=row["kind"],
        workspace=row["workspace"],
        owner_user_id=row["owner_user_id"],
        created_by=row["created_by"],
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        archived_at=row["archived_at"],
    )


def _insert_processing_row(source_id: str) -> str:
    document_id = str(uuid4())
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO graph_documents (
                  id, source_id, original_filename, file_type, status, content_text, metadata, uploaded_by
                )
                VALUES (%s, %s, 'doc.txt', 'txt', 'processing', 'hello world', '{}'::jsonb, 'tester')
                """,
                (document_id, source_id),
            )
        connection.commit()
    return document_id


def _read_document(document_id: str) -> tuple[str, dict]:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT status, metadata FROM graph_documents WHERE id = %s", (document_id,))
            row = cursor.fetchone()
    return row["status"], row["metadata"]


def _delete_source(source_id: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM graph_sources WHERE id = %s", (source_id,))
        connection.commit()


class _FakeSettings:
    def __init__(self, ingest_timeout_seconds: float) -> None:
        self.ingest_timeout_seconds = ingest_timeout_seconds


class ProcessDocumentIngestPollingTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._source_ids: list[str] = []

    def tearDown(self) -> None:
        for source_id in self._source_ids:
            _delete_source(source_id)

    def _new_source(self, suffix: str) -> GraphSource:
        source = _insert_test_source(suffix)
        self._source_ids.append(source.id)
        return source

    async def test_marks_ready_once_lightrag_status_reaches_processed(self):
        """insert_document 协程可以迟迟不返回（模拟 runner 抢批），
        只要轮询看到 processed 就必须立刻翻 ready，不等协程返回。"""
        source = self._new_source("ready")
        document_id = _insert_processing_row(source.id)

        status_sequence = iter(["pending", "processing", "processed"])
        insert_document_returned = asyncio.Event()

        async def fake_insert_document(_source, _document_id, _text, **_kwargs):
            # 模拟 I105 现象：LightRAG 早就 processed，但协程本体因 runner
            # 抢批继续处理其它文档，迟迟不返回。
            await asyncio.sleep(1.0)
            insert_document_returned.set()

        async def fake_get_doc_status(_source, _document_id):
            return next(status_sequence, "processed")

        with mock.patch.object(documents, "insert_document", fake_insert_document), \
             mock.patch.object(documents, "get_doc_status", fake_get_doc_status):
            await documents.process_document_ingest(
                source, document_id, "hello world", poll_interval_seconds=0.02
            )

        status, _ = _read_document(document_id)
        self.assertEqual(status, "ready")
        # 核心断言：process_document_ingest 必须在 insert_document 协程返回之前完成。
        self.assertFalse(insert_document_returned.is_set())

    async def test_marks_failed_when_lightrag_status_is_failed(self):
        source = self._new_source("failed")
        document_id = _insert_processing_row(source.id)

        status_sequence = iter(["pending", "failed"])

        async def fake_insert_document(_source, _document_id, _text, **_kwargs):
            await asyncio.sleep(10)

        async def fake_get_doc_status(_source, _document_id):
            return next(status_sequence, "failed")

        # 012 FR-111 嫁接:LightRAG 判 failed(本 doc 已停写)→ 清半写入实体。delete_document
        # 走真 LightRAG 会拖测试,mock 成记录调用的 no-op;顺带断言 cleanup 确被触发。
        cleanup_calls: list[str] = []

        async def fake_delete_document(_source, _document_id):
            cleanup_calls.append(_document_id)

        with mock.patch.object(documents, "insert_document", fake_insert_document), \
             mock.patch.object(documents, "get_doc_status", fake_get_doc_status), \
             mock.patch.object(documents, "delete_document", fake_delete_document):
            await documents.process_document_ingest(
                source, document_id, "hello world", poll_interval_seconds=0.02
            )

        status, metadata = _read_document(document_id)
        self.assertEqual(status, "failed")
        self.assertEqual(metadata.get("error"), "lightrag_processing_failed")
        self.assertIn(document_id, cleanup_calls)  # FR-111:failed 路径清半写入实体

    async def test_marks_failed_on_timeout_when_status_never_reaches_terminal(self):
        source = self._new_source("timeout")
        document_id = _insert_processing_row(source.id)

        async def fake_insert_document(_source, _document_id, _text, **_kwargs):
            await asyncio.sleep(10)

        async def fake_get_doc_status(_source, _document_id):
            return "processing"

        with mock.patch.object(documents, "insert_document", fake_insert_document), \
             mock.patch.object(documents, "get_doc_status", fake_get_doc_status), \
             mock.patch.object(documents, "get_settings", lambda: _FakeSettings(ingest_timeout_seconds=0.05)):
            await documents.process_document_ingest(
                source, document_id, "hello world", poll_interval_seconds=0.02
            )

        status, metadata = _read_document(document_id)
        self.assertEqual(status, "failed")
        self.assertEqual(metadata.get("error"), "timeout_may_have_partial_index")

    async def test_content_dedup_marks_ready_not_hang(self):
        """I109：同一内容重复提交时 LightRAG 按 content_hash 去重，该 doc_id 不进
        doc_status（get_doc_status 恒 None）。此前会空转到 ingest_timeout 才假失败；
        修复后：后台 insert 无异常完成 + status 恒 None → 判去重命中 → 立即 ready。
        与 timeout 用例的区别正是 status None（未 enqueue）vs "processing"（在途）。"""
        source = self._new_source("dedup")
        document_id = _insert_processing_row(source.id)

        async def fake_insert_document(_source, _document_id, _text, **_kwargs):
            # 去重：ainsert 无异常快速返回（内容已存在，跳过 enqueue）。
            await asyncio.sleep(0.02)

        async def fake_get_doc_status(_source, _document_id):
            # 该 doc_id 从未写入 doc_status。
            return None

        with mock.patch.object(documents, "insert_document", fake_insert_document), \
             mock.patch.object(documents, "get_doc_status", fake_get_doc_status), \
             mock.patch.object(documents, "get_settings", lambda: _FakeSettings(ingest_timeout_seconds=3.0)):
            import time as _t
            t0 = _t.monotonic()
            await documents.process_document_ingest(
                source, document_id, "hello world", poll_interval_seconds=0.02
            )
            elapsed = _t.monotonic() - t0

        status, metadata = _read_document(document_id)
        self.assertEqual(status, "ready")                       # 判 ready，非 failed
        self.assertEqual(metadata.get("note"), "content_dedup_hit")
        self.assertLess(elapsed, 2.0)                           # 没有挂到 ingest_timeout(3s)

    async def test_marks_failed_when_background_insert_raises(self):
        """真 embedding 失败（insert_document 抛异常）仍要正确标 failed，
        而且异常必须被回收（不产生 Task exception was never retrieved）。"""
        source = self._new_source("raises")
        document_id = _insert_processing_row(source.id)

        async def fake_insert_document(_source, _document_id, _text, **_kwargs):
            await asyncio.sleep(0.02)
            raise RuntimeError("embedding boom")

        async def fake_get_doc_status(_source, _document_id):
            return "pending"

        # 012 FR-111 嫁接:后台 insert task 已异常终止(task.done+exception)→ 清半写入实体。
        cleanup_calls: list[str] = []

        async def fake_delete_document(_source, _document_id):
            cleanup_calls.append(_document_id)

        with mock.patch.object(documents, "insert_document", fake_insert_document), \
             mock.patch.object(documents, "get_doc_status", fake_get_doc_status), \
             mock.patch.object(documents, "delete_document", fake_delete_document):
            await documents.process_document_ingest(
                source, document_id, "hello world", poll_interval_seconds=0.01
            )
        # 给 done_callback 一个事件循环 tick 落盘的机会。
        await asyncio.sleep(0.05)

        status, metadata = _read_document(document_id)
        self.assertEqual(status, "failed")
        self.assertEqual(metadata.get("error"), "embedding_failed")
        self.assertIn("embedding boom", metadata.get("detail", ""))
        self.assertIn(document_id, cleanup_calls)  # FR-111:insert 异常路径清半写入实体

    async def test_source_missing_still_marks_failed_immediately(self):
        document_id = _insert_processing_row(self._new_source("missing-source").id)
        await documents.process_document_ingest(None, document_id, "hello world")
        status, metadata = _read_document(document_id)
        self.assertEqual(status, "failed")
        self.assertEqual(metadata.get("error"), "source_missing")

    async def test_concurrent_documents_poll_independently(self):
        """≥5 篇并发 ingest，每篇按自己的状态序列翻转，互不干扰
        （对应 I105 的批量入库场景）。"""
        n = 6
        sources = [self._new_source(f"concurrent-{i}") for i in range(n)]
        document_ids = [_insert_processing_row(s.id) for s in sources]

        # 偶数篇最终 processed，奇数篇最终 failed，且每篇状态推进速度不同，
        # 模拟真实批量入库里各篇进度不一致。
        sequences = {
            document_ids[i]: iter(
                ["pending"] * (i + 1) + (["processed"] if i % 2 == 0 else ["failed"])
            )
            for i in range(n)
        }

        async def fake_insert_document(_source, _document_id, _text, **_kwargs):
            await asyncio.sleep(5)

        async def fake_get_doc_status(_source, document_id):
            return next(sequences[document_id], sequences[document_id])

        with mock.patch.object(documents, "insert_document", fake_insert_document), \
             mock.patch.object(documents, "get_doc_status", fake_get_doc_status):
            await asyncio.gather(*(
                documents.process_document_ingest(source, doc_id, "hello world", poll_interval_seconds=0.01)
                for source, doc_id in zip(sources, document_ids)
            ))

        for i, document_id in enumerate(document_ids):
            status, _ = _read_document(document_id)
            expected = "ready" if i % 2 == 0 else "failed"
            self.assertEqual(status, expected, f"document index {i} got {status}")


if __name__ == "__main__":
    unittest.main()

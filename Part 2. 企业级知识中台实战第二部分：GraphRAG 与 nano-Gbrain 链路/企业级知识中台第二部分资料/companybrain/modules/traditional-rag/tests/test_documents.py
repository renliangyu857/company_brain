"""Feature 003 · 上传与文档适配 · traditional 模块层验收(考卷见 specs/003-upload-adaptation/acceptance-manifest.md)。

本文件承载:
- AM-011 detect_file_type 错误文案三源对齐(本 cluster T1)
- AM-013 扫描件 0-chunk 不假 ready(后续 cluster)
- AM-014 文件级幂等 chunk 不翻倍(后续 cluster)
- AM-017/020 由 graph 侧 test_documents.py 承载(见 modules/graph-rag)
后续 cluster 逐步补齐,当前只实现 AM-011。
"""

import asyncio
import unittest
from uuid import uuid4

import os

from traditional_rag.core.documents import (
    TraditionalRagError,
    _index_pdf_markdown,
    complete_upload_job,
    create_uploaded_document,
    delete_document,
    detect_file_type,
    get_document_by_id,
)
from traditional_rag.core.sources import create_source
from traditional_rag.core.types import UserContext
from traditional_rag.db import get_connection


def _run(coro):
    return asyncio.run(coro)


class DetectFileTypeErrorMsgTest(unittest.TestCase):
    def test_am011_detect_file_type_error_msg_aligned(self):
        # 不支持类型触发 unsupported_file_type;错误文案不再列图片/音频/视频
        with self.assertRaises(TraditionalRagError) as ctx:
            detect_file_type("archive.zip", b"PK\x03\x04rest")
        msg = str(ctx.exception)
        for banned in ("图片", "音频", "视频"):
            self.assertNotIn(banned, msg, f"错误文案不应再列被诚实拒收的媒体类型: {banned}")
        # 文案列出的可用类型与收窄后白名单语义一致(抽查 8 类关键字均在)
        for available in ("PDF", "DOCX", "CSV", "XLSX", "Markdown", "TXT", "HTML", "JSON"):
            self.assertIn(available, msg, f"错误文案应列出白名单类型: {available}")


class TraditionalIdempotencyTest(unittest.TestCase):
    """AM-014 文件级幂等(FR-150)+ delete_document(FR-153),真 postgres 集成,隔离清理。

    chunk 非翻倍用合成 chunk 断(dedup 阻止第二次建 doc→无第二次处理→chunk 不翻倍);
    真实入库产 chunk 的端到端归 T8 AM-012。
    """

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am014-{uuid4().hex[:8]}", username="am014", is_admin=True)
        self.source = _run(create_source(self.user, f"am014-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM traditional_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def _doc_count(self) -> int:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) AS n FROM traditional_documents WHERE source_id = %s AND archived_at IS NULL",
                    (self.source.id,),
                )
                return cursor.fetchone()["n"]

    def _chunk_count(self, document_id: str) -> int:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "SELECT count(*) AS n FROM traditional_chunks WHERE document_id = %s",
                    (document_id,),
                )
                return cursor.fetchone()["n"]

    def _insert_synthetic_chunk(self, document_id: str, idx: int) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO traditional_chunks
                      (id, document_id, source_id, chunk_index, chunk_text, embedding, embedding_model, embedding_dimensions)
                    VALUES (%s, %s, %s, %s, %s, %s::vector, %s, %s)
                    """,
                    (uuid4().hex, document_id, self.source.id, idx, f"chunk {idx} 华东区净利润 1234 万",
                     "[" + ",".join(["0.1"] * 1024) + "]", "test-embed", 1024),
                )
            connection.commit()

    def test_am014_traditional_same_hash_no_duplicate_chunk(self):
        content = "# 幂等\n\n华东区净利润 = 1234 万".encode("utf-8")
        first = _run(create_uploaded_document(self.user, self.source.id, "fact.md", content))
        self.assertFalse(first.deduplicated)
        # 模拟首次入库产 N=2 chunk(避免依赖 embedding 服务)
        self._insert_synthetic_chunk(first.document.id, 0)
        self._insert_synthetic_chunk(first.document.id, 1)
        n = self._chunk_count(first.document.id)
        self.assertEqual(n, 2)

        # 第二次上传同内容 → content_hash 命中 → 幂等跳过,返回既有 document
        second = _run(create_uploaded_document(self.user, self.source.id, "fact.md", content))
        self.assertTrue(second.deduplicated)
        self.assertEqual(second.document.id, first.document.id)

        # declared: document 计数=1(未翻倍);模块层实际 chunk 行数=N(非 2N)
        self.assertEqual(self._doc_count(), 1)
        self.assertEqual(self._chunk_count(first.document.id), n)

    def test_fr153_delete_document_removes_chunks(self):
        content = b"# del\n\ncontent to delete"
        res = _run(create_uploaded_document(self.user, self.source.id, "del.md", content))
        self._insert_synthetic_chunk(res.document.id, 0)
        self.assertEqual(self._chunk_count(res.document.id), 1)

        removed = _run(delete_document(self.user, res.document.id))
        self.assertTrue(removed)
        # 文档级删除 → 该 doc 的 chunk 行数归零(cascade),document 也消失
        self.assertEqual(self._chunk_count(res.document.id), 0)
        self.assertEqual(self._doc_count(), 0)

    def test_purge_route_hard_delete_vs_soft_archive(self):
        from traditional_rag.http.routes.documents import delete_document_route

        # purge=True → 硬删 + FK cascade 清 chunk
        res = _run(create_uploaded_document(self.user, self.source.id, "purge.md", b"# purge\n\nhard delete"))
        self._insert_synthetic_chunk(res.document.id, 0)
        self.assertEqual(self._chunk_count(res.document.id), 1)
        out = _run(delete_document_route(res.document.id, purge=True, user=self.user))
        self.assertTrue(out.get("purged"))
        self.assertTrue(out.get("deleted"))
        self.assertEqual(self._chunk_count(res.document.id), 0)

        # purge=False(默认)→ 软归档,不硬删(向后兼容,现有行为不变)
        res2 = _run(create_uploaded_document(self.user, self.source.id, "arch.md", b"# arch\n\nsoft archive"))
        # 直接调函数须显式 purge=False:FastAPI 下 Query(False) 会解析为 bool False,但直调时默认是 Query 对象(truthy)
        out2 = _run(delete_document_route(res2.document.id, purge=False, user=self.user))
        self.assertTrue(out2.get("archived"))
        self.assertNotIn("purged", out2)


def _empty_pdf() -> bytes:
    """无文本层 PDF(空内容流,模拟扫描件):%PDF 头合法但 MinerU 抽不出文 → 应 0-chunk 不假 ready。"""
    body = (
        "%PDF-1.4\n"
        "1 0 obj<</Type/Catalog/Pages 2 0 R>>endobj\n"
        "2 0 obj<</Type/Pages/Kids[3 0 R]/Count 1>>endobj\n"
        "3 0 obj<</Type/Page/Parent 2 0 R/MediaBox[0 0 612 792]/Contents 4 0 R>>endobj\n"
        "4 0 obj<</Length 0>>stream\n\nendstream endobj\n"
        "trailer<</Root 1 0 R>>\n%%EOF"
    )
    return body.encode("latin-1")


class ScannedPdfNoFakeReadyTest(unittest.TestCase):
    """AM-013:扫描件(无文本层)pdf 接受入库,但抽不出文时 chunk=0 且 status 非 ready(不假装可用)。

    需 MinerU 远程解析(~60s)。RUN_PDF_E2E=0 可跳过快速迭代。
    """

    def setUp(self) -> None:
        if os.environ.get("RUN_PDF_E2E", "1") == "0":
            self.skipTest("RUN_PDF_E2E=0(跳过慢 MinerU pdf)")
        self.user = UserContext(user_id=f"am013-{uuid4().hex[:6]}", username="am013", is_admin=True)
        self.source = _run(create_source(self.user, f"am013-{uuid4().hex[:6]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM traditional_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def _chunk_count(self, document_id: str) -> int:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) AS n FROM traditional_chunks WHERE document_id = %s", (document_id,))
                return cursor.fetchone()["n"]

    def test_am013_scanned_pdf_accepted_not_fake_ready(self):
        # %PDF 头合法 → 接受入库(有 document 行)
        res = _run(create_uploaded_document(self.user, self.source.id, "scan.pdf", _empty_pdf()))
        self.assertIsNotNone(res.document.id)
        # 引擎抽不出文 → 不标 ready(诚实 0-chunk / 失败态),chunk=0
        complete_upload_job(res.job.id)
        doc = _run(get_document_by_id(res.document.id))
        self.assertEqual(self._chunk_count(res.document.id), 0, "扫描件抽不出文应 chunk=0")
        self.assertNotEqual(doc.status, "ready", "抽不出文时不得假装 ready")


class ZeroChunkAndUnknownTypeTest(unittest.TestCase):
    """001 T7:PDF 0-chunk 守卫(FR-109/AM-111)+ 未知类型不兜底 ready(FR-110/AM-112)。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am112-{uuid4().hex[:6]}", username="am112", is_admin=True)
        self.source = _run(create_source(self.user, f"am112-{uuid4().hex[:6]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    "DELETE FROM traditional_documents WHERE source_id = %s", (self.source.id,)
                )
                cursor.execute("DELETE FROM traditional_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def test_am111_zero_chunk_pdf_marked_failed(self):
        # FR-109:PDF 解析无 markdown_path(扫描件无文本层)→ 抛 empty_chunks,
        # 上层 complete_upload_job 转 _mark_job_failed,不再让 _mark_pdf_ready 把 0-chunk PDF 标 ready。
        with self.assertRaises(TraditionalRagError) as ctx:
            _index_pdf_markdown("job-am111", None, {"markdown_path": None})
        self.assertEqual(ctx.exception.code, "empty_chunks")
        with self.assertRaises(TraditionalRagError) as ctx2:
            _index_pdf_markdown("job-am111", None, {})  # 无 markdown_path 键同样失败
        self.assertEqual(ctx2.exception.code, "empty_chunks")

    def test_am112_unknown_type_marked_failed_not_ready(self):
        # FR-110:未被 text/csv/xlsx/media/pdf 已知分支命中的类型 → 标 failed(unsupported_file_type),不兜底 ready。
        # DB check 约束当前只允许已被分支覆盖的类型,故未知类型无法真存库;用 monkeypatch 令 md 类型
        # 暂时不被 text 分支命中(等价"未知类型到达入库任务"),验证落到诚实失败分支而非 _mark_non_pdf_ready。
        import traditional_rag.core.documents as docmod

        res = _run(create_uploaded_document(self.user, self.source.id, "note.md", b"# hi\nbody"))
        original = docmod.INDEXABLE_TEXT_FILE_TYPES
        docmod.INDEXABLE_TEXT_FILE_TYPES = frozenset()
        try:
            job = complete_upload_job(res.job.id)
        finally:
            docmod.INDEXABLE_TEXT_FILE_TYPES = original
        doc = _run(get_document_by_id(res.document.id))
        self.assertEqual(doc.status, "failed", "未知类型不得假 ready,应 failed")
        self.assertNotEqual(doc.status, "ready")
        self.assertIsNotNone(job)
        self.assertEqual((job.error or {}).get("error"), "unsupported_file_type")


if __name__ == "__main__":
    unittest.main()

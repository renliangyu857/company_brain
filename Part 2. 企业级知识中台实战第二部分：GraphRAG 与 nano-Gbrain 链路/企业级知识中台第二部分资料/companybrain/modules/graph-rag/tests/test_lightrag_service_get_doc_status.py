"""I105：get_doc_status 必须兼容 LightRAG 两种真实返回形态。

真跑坐实的 bug：aget_docs_by_ids 的类型注解写 dict[str, DocProcessingStatus]，
但 PGDocStatusStorage.get_by_id() 实际返回 plain dict（lightrag/kg/postgres_impl.py
PGDocStatusStorage.get_by_id 直接 `return dict(status=result[0]["status"], ...)`）。
process_document_ingest 首次真实并发验证时就是被这处 AttributeError 挡住
（'dict' object has no attribute 'status'），必须专门测两种形态。
"""

import unittest
from dataclasses import dataclass
from unittest import mock

from graph_rag.core import lightrag_service
from graph_rag.core.sources import GraphSource


def _fake_source() -> GraphSource:
    return GraphSource(
        id="src-1",
        name="fake",
        description="",
        kind="private",
        workspace="ws-1",
        owner_user_id="tester",
        created_by="tester",
        created_at=None,
        updated_at=None,
        archived_at=None,
    )


@dataclass
class _FakeDocProcessingStatus:
    status: str


class _FakeRag:
    def __init__(self, statuses: dict) -> None:
        self._statuses = statuses

    async def aget_docs_by_ids(self, ids):
        return {doc_id: self._statuses[doc_id] for doc_id in ids if doc_id in self._statuses}


class GetDocStatusTest(unittest.IsolatedAsyncioTestCase):
    async def test_reads_status_from_real_pg_dict_shape(self):
        """真实 PGDocStatusStorage.get_by_id 返回形态：plain dict。"""
        rag = _FakeRag({"doc-1": {"status": "processed", "content_length": 10}})
        with mock.patch.object(lightrag_service, "get_lightrag", mock.AsyncMock(return_value=rag)):
            status = await lightrag_service.get_doc_status(_fake_source(), "doc-1")
        self.assertEqual(status, "processed")

    async def test_reads_status_from_dataclass_shape(self):
        """兼容文档标注的 DocProcessingStatus 对象形态（防未来存储后端换回对象）。"""
        rag = _FakeRag({"doc-1": _FakeDocProcessingStatus(status="failed")})
        with mock.patch.object(lightrag_service, "get_lightrag", mock.AsyncMock(return_value=rag)):
            status = await lightrag_service.get_doc_status(_fake_source(), "doc-1")
        self.assertEqual(status, "failed")

    async def test_returns_none_when_document_not_found(self):
        rag = _FakeRag({})
        with mock.patch.object(lightrag_service, "get_lightrag", mock.AsyncMock(return_value=rag)):
            status = await lightrag_service.get_doc_status(_fake_source(), "doc-missing")
        self.assertIsNone(status)


if __name__ == "__main__":
    unittest.main()

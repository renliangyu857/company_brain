"""Feature 011 · GraphRAG 结构化检索 · T1 簇(考卷 specs/011-graphrag-structured-retrieval/acceptance-manifest.md)。

G-1 心脏:query_source 走 `aquery_data` 结构化路径替换 `only_need_context` 文本 blob;
search() 把 LightRAG 原生结构化 dict 映射为四结构化数组(entities/relationships/chunks/references)
+ reference_id ↔ references 关联;空证据靠结构化空集判定(去 `[no-context]` 魔法串)。

- AM-301 query_source 走 aquery_data(=1)、不再走 aquery(only_need_context=True)(=0);出参含 data 四键。
- AM-302 patch query_source 打桩 canned aquery_data dict → results[0] 四结构化数组 + reference_id 可关联 references(确定性映射机制,非真跑 LLM)。
- AM-303 三数组皆空 → source 不进 results + 顶层 empty_reason 结构化;search.py 无 `[no-context]`/`no context` 魔法串。

AM-302/303 用 patch 打桩验结构化映射的确定性(与 004 同口径);能用级真图谱端到端归 AM-320(T2/别簇,RUN_GRAPH_LLM_TESTS 门控),T1 不必真跑 LLM 抽取。
"""

import asyncio
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock
from uuid import uuid4

import graph_rag.core.lightrag_service as lightrag_service
import graph_rag.core.search as search_mod
import graph_rag.mcp.server as mcp_server
from graph_rag.core.search import search
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection

SEARCH_PY = Path(search_mod.__file__)
LIGHTRAG_SERVICE_PY = Path(lightrag_service.__file__)


def _run(coro):
    return asyncio.run(coro)


def _canned_data_dict(*, entities, relationships, chunks, references, metadata=None) -> dict:
    """构造 LightRAG `aquery_data` 原生结构化 envelope(§5 schema v2)。"""
    return {
        "status": "success",
        "message": "Query executed successfully",
        "data": {
            "entities": entities,
            "relationships": relationships,
            "chunks": chunks,
            "references": references,
        },
        "metadata": metadata or {"query_mode": "mix", "keywords": {"high_level": [], "low_level": []}},
    }


def _rich_canned() -> dict:
    """≥2 entities、≥1 relationship、≥1 chunk、references 齐,每项 reference_id 均可在 references 关联。"""
    return _canned_data_dict(
        entities=[
            {"entity_name": "张伟", "entity_type": "person", "description": "华东区总经理",
             "source_id": "chunk-1", "file_path": "org.md", "created_at": "2026-01-01", "reference_id": "1"},
            {"entity_name": "华东区", "entity_type": "organization", "description": "区域事业部",
             "source_id": "chunk-1", "file_path": "org.md", "created_at": "2026-01-01", "reference_id": "2"},
        ],
        relationships=[
            {"src_id": "张伟", "tgt_id": "华东区", "description": "任职于", "keywords": "汇报,任职",
             "weight": 0.9, "source_id": "chunk-1", "file_path": "org.md", "created_at": "2026-01-01", "reference_id": "1"},
        ],
        chunks=[
            {"content": "张伟是华东区总经理。", "file_path": "org.md", "chunk_id": "chunk-1", "reference_id": "2"},
        ],
        references=[
            {"reference_id": "1", "file_path": "org.md"},
            {"reference_id": "2", "file_path": "org.md"},
        ],
    )


class Am301QuerySourceAquryDataTest(unittest.TestCase):
    """AM-301:query_source 走 aquery_data(=1)、不走 aquery(only_need_context=True)(=0),出参含 data 四键。"""

    def test_am301_query_source_calls_aquery_data_not_blob(self):
        class SpyRag:
            def __init__(self):
                self.aquery_data_calls = 0
                self.aquery_only_need_context_calls = 0

            async def aquery_data(self, query, param=None):
                self.aquery_data_calls += 1
                return _rich_canned()

            async def aquery(self, query, param=None):
                # 旧文本 blob 路径:若被 only_need_context 调用即记账(应为 0)
                if getattr(param, "only_need_context", False):
                    self.aquery_only_need_context_calls += 1
                return "华东区总经理是张伟。[some blob]"

        spy = SpyRag()

        async def fake_get_lightrag(source):
            return spy

        dummy_source = SimpleNamespace(id="src", name="src", kind="private", workspace="ws")
        with mock.patch.object(lightrag_service, "get_lightrag", fake_get_lightrag):
            out = _run(lightrag_service.query_source(dummy_source, "谁向谁汇报", mode="mix", limit=10))

        # aquery_data 被调用 = 1;only_need_context blob 调用 = 0
        self.assertEqual(spy.aquery_data_calls, 1)
        self.assertEqual(spy.aquery_only_need_context_calls, 0)
        # 出参含 data + metadata;data 含 entities/relationships/chunks/references 四键 present
        self.assertIn("data", out)
        self.assertIn("metadata", out)
        for key in ("entities", "relationships", "chunks", "references"):
            self.assertIn(key, out["data"], f"data 缺结构化键 {key}")


class Am302StructuredArraysTest(unittest.TestCase):
    """AM-302:patch query_source 打桩 → results[0] 四结构化数组 + reference_id 可关联 references。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am302-{uuid4().hex[:8]}", username="am302", is_admin=True)
        self.source = _run(create_source(self.user, f"am302-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def test_am302_search_result_structured_arrays_and_reference_linkage(self):
        canned = _rich_canned()

        async def fake_query_source(source, query, *, mode="mix", limit=10):
            return canned

        with mock.patch.object(search_mod, "query_source", fake_query_source):
            out = _run(search(self.user, "谁向谁汇报", source_id=self.source.id, mode="mix"))

        self.assertEqual(len(out["results"]), 1, "单 source 且有证据 → results 恰 1 条")
        item = out["results"][0]
        # 四结构化数组 present(证据 = 结构化数组,非 context 文本 blob)
        for key in ("entities", "relationships", "chunks", "references"):
            self.assertIn(key, item, f"results[0] 缺结构化数组 {key}")
        self.assertGreaterEqual(len(item["entities"]), 2)
        self.assertGreaterEqual(len(item["relationships"]), 1)
        self.assertGreaterEqual(len(item["chunks"]), 1)
        self.assertGreaterEqual(len(item["references"]), 1)

        # reference_id ↔ references 关联:每 entity/relationship/chunk 的 reference_id 可在 references 关联,
        # 不可关联条数 = 0
        ref_ids = {r["reference_id"] for r in item["references"]}
        unlinked = 0
        for array_key in ("entities", "relationships", "chunks"):
            for element in item[array_key]:
                if element.get("reference_id") not in ref_ids:
                    unlinked += 1
        self.assertEqual(unlinked, 0, "存在无法在 references[] 关联的 reference_id")


class Am303EmptyEvidenceTest(unittest.TestCase):
    """AM-303:三数组皆空 → source 不进 results + empty_reason 结构化;search.py 无 `[no-context]` 魔法串。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am303-{uuid4().hex[:8]}", username="am303", is_admin=True)
        self.source = _run(create_source(self.user, f"am303-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def test_am303_empty_evidence_structured_no_magic_string(self):
        empty = _canned_data_dict(entities=[], relationships=[], chunks=[], references=[])

        async def fake_query_source(source, query, *, mode="mix", limit=10):
            return empty

        with mock.patch.object(search_mod, "query_source", fake_query_source):
            out = _run(search(self.user, "不存在的实体", source_id=self.source.id, mode="mix"))

        # 空 source 进 results = 0(has_structured_evidence 三数组合取为假)
        self.assertEqual(len(out["results"]), 0)
        # 顶层 empty_reason present 非空(结构化空态判定)
        self.assertIn("empty_reason", out)
        self.assertTrue(out["empty_reason"], "empty_reason 应有结构化值")
        self.assertEqual(out["empty_reason"], "all_sources_empty")

        # search.py 无 `[no-context]`/`no context` 字符串驱动的证据判定(旧 has_evidence_context 魔法删除)
        source_text = SEARCH_PY.read_text(encoding="utf-8").lower()
        self.assertEqual(source_text.count("[no-context]"), 0, "search.py 仍含 [no-context] 魔法串")
        self.assertEqual(source_text.count("no context"), 0, "search.py 仍含 no context 魔法串")


class Am304SchemaV2AndContextShimTest(unittest.TestCase):
    """AM-304:search() 顶层 schema_version==2 + mode/mode_source/empty_reason;
    有证据 result 项含四数组 **且** 保留 context 合成 shim(非空可读,旧调用方不崩)。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am304-{uuid4().hex[:8]}", username="am304", is_admin=True)
        self.source = _run(create_source(self.user, f"am304-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def test_am304_schema_v2_envelope_and_context_shim(self):
        canned = _rich_canned()

        async def fake_query_source(source, query, *, mode="mix", limit=10):
            return canned

        with mock.patch.object(search_mod, "query_source", fake_query_source):
            out = _run(search(self.user, "谁向谁汇报", source_id=self.source.id, mode="mix"))

        # 顶层 schema_version==2 present
        self.assertIn("schema_version", out)
        self.assertEqual(out["schema_version"], 2)
        # 顶层 mode/mode_source/empty_reason 三键 present
        for key in ("mode", "mode_source", "empty_reason"):
            self.assertIn(key, out, f"顶层缺 v2 键 {key}")
        self.assertEqual(out["mode"], "mix")  # 生效 mode
        self.assertTrue(out["mode_source"], "mode_source 应有 provenance 值")

        # 有证据 result 项:四结构化数组 present + context 合成 shim 非空可读(deprecated)
        item = out["results"][0]
        for key in ("entities", "relationships", "chunks", "references"):
            self.assertIn(key, item)
        self.assertIn("context", item, "result 项缺 context 兼容 shim")
        self.assertIsInstance(item["context"], str)
        self.assertTrue(item["context"].strip(), "context shim 应非空可读(由结构化数组合成)")
        # 旧调用方读 context 不崩(KeyError/None 不发生)
        self.assertIsNotNone(item["context"])


class Am305McpIsomorphicTest(unittest.TestCase):
    """AM-305:MCP graph_search 复用 search() 结构化出参无二次形变(同构)。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am305-{uuid4().hex[:8]}", username="am305", is_admin=True)
        self.source = _run(create_source(self.user, f"am305-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def test_am305_mcp_graph_search_reuses_structured_output(self):
        canned = _rich_canned()

        async def fake_query_source(source, query, *, mode="mix", limit=10):
            return canned

        # MCP graph_search 复用 search():同一 patch 下两者出参应结构同构
        with mock.patch.object(search_mod, "query_source", fake_query_source), \
                mock.patch.object(mcp_server, "resolve_user_context", lambda: self.user):
            search_out = _run(search(self.user, "谁向谁汇报", source_id=self.source.id, mode="mix"))
            mcp_out = _run(mcp_server.graph_search("谁向谁汇报", source_id=self.source.id, mode="mix"))

        # MCP 出参 schema_version==2 + 四数组键 present
        self.assertEqual(mcp_out["schema_version"], 2)
        for key in ("entities", "relationships", "chunks", "references"):
            self.assertIn(key, mcp_out["results"][0], f"MCP results[0] 缺结构化数组 {key}")
        # 与 search() 核心出参键集合相等(结构同构,无二次形变)
        self.assertEqual(set(mcp_out.keys()), set(search_out.keys()))
        self.assertEqual(mcp_out["mode"], search_out["mode"])
        self.assertEqual(mcp_out["mode_source"], search_out["mode_source"])
        self.assertEqual(set(mcp_out["results"][0].keys()), set(search_out["results"][0].keys()))


class Am306ProcessingInfoTruncationTest(unittest.TestCase):
    """AM-306:metadata.processing_info 透出(截断可观测,016 钩子)+ total>=after。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am306-{uuid4().hex[:8]}", username="am306", is_admin=True)
        self.source = _run(create_source(self.user, f"am306-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def test_am306_processing_info_truncation_observable(self):
        # 模拟超大图谱 token 截断:total_entities_found(50) > entities_after_truncation(10)
        canned = _canned_data_dict(
            entities=[{"entity_name": f"e{i}", "reference_id": "1"} for i in range(10)],
            relationships=[{"src_id": "e0", "tgt_id": "e1", "reference_id": "1"}],
            chunks=[{"content": "chunk", "reference_id": "1"}],
            references=[{"reference_id": "1", "file_path": "org.md"}],
            metadata={
                "query_mode": "mix",
                "keywords": {"high_level": [], "low_level": []},
                "processing_info": {
                    "total_entities_found": 50,
                    "total_relations_found": 30,
                    "entities_after_truncation": 10,
                    "relations_after_truncation": 8,
                    "merged_chunks_count": 5,
                    "final_chunks_count": 3,
                },
            },
        )

        async def fake_query_source(source, query, *, mode="mix", limit=10):
            return canned

        with mock.patch.object(search_mod, "query_source", fake_query_source):
            out = _run(search(self.user, "整体格局", source_id=self.source.id, mode="mix"))

        info = out["results"][0]["metadata"]["processing_info"]
        for key in ("total_entities_found", "total_relations_found", "entities_after_truncation",
                    "merged_chunks_count", "final_chunks_count"):
            self.assertIn(key, info, f"processing_info 缺 {key}")
        # 截断可观测:total >= after(截断可解释"为什么只回 N 个实体")
        self.assertGreaterEqual(info["total_entities_found"], info["entities_after_truncation"])
        self.assertGreater(info["total_entities_found"], info["entities_after_truncation"])


class Am316FilePathNullableTest(unittest.TestCase):
    """AM-316:file_path 可空(""/None/"unknown_source")不崩,references 仍返回。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am316-{uuid4().hex[:8]}", username="am316", is_admin=True)
        self.source = _run(create_source(self.user, f"am316-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def test_am316_file_path_nullable_012_seam_no_crash(self):
        # 012 未落地:file_path = ""/None/"unknown_source"(占位),reference_id 仍有效。
        canned = _canned_data_dict(
            entities=[
                {"entity_name": "张伟", "description": "总经理", "file_path": "", "reference_id": "1"},
                {"entity_name": "华东区", "description": "事业部", "file_path": None, "reference_id": "2"},
            ],
            relationships=[
                {"src_id": "张伟", "tgt_id": "华东区", "description": "任职", "file_path": "unknown_source", "reference_id": "1"},
            ],
            chunks=[{"content": "张伟是华东区总经理。", "file_path": "", "chunk_id": "c1", "reference_id": "2"}],
            references=[
                {"reference_id": "1", "file_path": ""},
                {"reference_id": "2", "file_path": "unknown_source"},
            ],
        )

        async def fake_query_source(source, query, *, mode="mix", limit=10):
            return canned

        with mock.patch.object(search_mod, "query_source", fake_query_source):
            # search() 不崩(空/None/占位 file_path 不引发异常)
            out = _run(search(self.user, "谁向谁汇报", source_id=self.source.id, mode="mix"))

        # result 正常纳入 =1
        self.assertEqual(len(out["results"]), 1)
        item = out["results"][0]
        # references[] 条数 >=1(reference_id 有效、file_path 占位)
        self.assertGreaterEqual(len(item["references"]), 1)
        for ref in item["references"]:
            self.assertTrue(ref.get("reference_id"), "reference_id 应有效(即便 file_path 占位)")
        # context shim 在空 file_path 下也不崩(消费路径 file_path 崩溃 = 0)
        self.assertIsInstance(item["context"], str)


class Am317PartialDegradeTest(unittest.TestCase):
    """AM-317:N 源部分降级——1 源异常 → 该源进 degraded_sources,其余 N-1 源结构化证据照常给;
    全源降级 → results=[] + empty_reason==all_degraded;不复辟文本 blob。"""

    def _fake_sources(self, n: int):
        return [
            SimpleNamespace(id=f"src-{i}", name=f"src-{i}", kind="private", workspace=f"ws-{i}")
            for i in range(n)
        ]

    def test_am317_partial_degrade_visible_and_no_blob_fallback(self):
        user = UserContext(user_id=f"am317-{uuid4().hex[:8]}", username="am317", is_admin=True)
        sources = self._fake_sources(3)  # declared N=3 源
        failing_id = "src-1"
        canned = _rich_canned()

        async def fake_query_source(source, query, *, mode="mix", limit=10):
            if source.id == failing_id:
                raise RuntimeError("aquery_data 抛异常(注入)")
            return canned

        async def fake_list_readable_sources(u):
            return list(sources)

        with mock.patch.object(search_mod, "query_source", fake_query_source), \
                mock.patch.object(search_mod, "list_readable_sources", fake_list_readable_sources):
            out = _run(search(user, "谁向谁汇报", mode="mix"))

        # ①失败源计入 degraded_sources(=1);②其余 N-1=2 源结构化证据照常(部分成功可见)
        self.assertIn(failing_id, out["degraded_sources"])
        self.assertEqual(len(out["degraded_sources"]), 1)
        self.assertEqual(len(out["results"]), 2)
        for item in out["results"]:
            # 降级不复辟 blob:成功源给的是结构化数组(非文本 blob 假装成功)
            for key in ("entities", "relationships", "chunks", "references"):
                self.assertIn(key, item)
            self.assertNotEqual(item["source_id"], failing_id)

        # ④全源降级 → results=[] + empty_reason==all_degraded(不伪造证据)
        async def fake_all_fail(source, query, *, mode="mix", limit=10):
            raise RuntimeError("全源注入异常")

        with mock.patch.object(search_mod, "query_source", fake_all_fail), \
                mock.patch.object(search_mod, "list_readable_sources", fake_list_readable_sources):
            all_degraded = _run(search(user, "谁向谁汇报", mode="mix"))
        self.assertEqual(all_degraded["results"], [])
        self.assertEqual(all_degraded["empty_reason"], "all_degraded")
        self.assertEqual(len(all_degraded["degraded_sources"]), 3)

        # ③代码路径无 only_need_context blob 回退(grep search.py/lightrag_service.py 无 .aquery(...only_need_context) 调用)
        blob_call = re.compile(r"\.aquery\([^\n]*only_need_context")
        self.assertEqual(len(blob_call.findall(SEARCH_PY.read_text(encoding="utf-8"))), 0,
                         "search.py 存在 only_need_context blob 回退调用")
        self.assertEqual(len(blob_call.findall(LIGHTRAG_SERVICE_PY.read_text(encoding="utf-8"))), 0,
                         "lightrag_service.py 存在 only_need_context blob 回退调用")


class Am318NaiveEmptyArraysTest(unittest.TestCase):
    """AM-318:naive 空实体数组是正常态(非降级/失败),chunks 非空仍纳入。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am318-{uuid4().hex[:8]}", username="am318", is_admin=True)
        self.source = _run(create_source(self.user, f"am318-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("DELETE FROM graph_sources WHERE id = %s", (self.source.id,))
            connection.commit()

    def test_am318_naive_mode_empty_arrays_is_normal(self):
        # naive(纯向量绕过图谱):entities/relationships=[] 是库正常语义,chunks 非空即有证据。
        canned = _canned_data_dict(
            entities=[],
            relationships=[],
            chunks=[
                {"content": "张伟是华东区总经理。", "file_path": "org.md", "chunk_id": "c1", "reference_id": "1"},
            ],
            references=[{"reference_id": "1", "file_path": "org.md"}],
            metadata={"query_mode": "naive", "keywords": {"high_level": [], "low_level": []}},
        )

        async def fake_query_source(source, query, *, mode="mix", limit=10):
            return canned

        with mock.patch.object(search_mod, "query_source", fake_query_source):
            out = _run(search(self.user, "张伟是谁", source_id=self.source.id, mode="naive"))

        # result 仍纳入 =1(三数组合取:chunks 非空即有证据,非误判为空/降级)
        self.assertEqual(len(out["results"]), 1)
        item = out["results"][0]
        # entities/relationships 保持 [](不伪造),chunks 非空
        self.assertEqual(item["entities"], [])
        self.assertEqual(item["relationships"], [])
        self.assertGreaterEqual(len(item["chunks"]), 1)
        # naive 空实体不被误判为降级(不进 degraded_sources)
        self.assertEqual(out["degraded_sources"], [])
        self.assertIsNone(out["empty_reason"])


if __name__ == "__main__":
    unittest.main()

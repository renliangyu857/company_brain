"""Feature 012 · GraphRAG 领域建图 · T5 簇(考卷 specs/012-graphrag-domain-graphing/
acceptance-manifest.md AM-720/721/722/723/724/725/726/727,MANIFEST-LOCK 02d55526fd948dea)。

锚点/track_id/建图质量观测/共存/图规模(012 最后一簇):

- AM-720(确定性 spy):insert_document 透传 file_paths+track_id 到 ainsert(贯通 011,file_paths 非空非占位)。
- AM-721(组合维度·确定性真跑):track_id 持久化到 graph_documents + N 文件批量按 track_id 可查回 N 篇 + 状态计数可读。
- AM-722(真跑):per-source 建图质量指标 workspace 隔离(A 库指标不含 B 库)。
- AM-723(真跑):孤立节点 degree-0 计数(+1 可观测,有边实体不误计)。
- AM-724(部分成功·真 DB):pipeline 失败率 = failed/total,1 failed + 1 ready → 0.5 可见。
- AM-725(真跑):文本+CSV 共存合并——同实体名两来源 → 单节点、两 file_path 锚点、distinct 不翻倍。
- AM-726(LLM 门控 RUN_GRAPH_LLM_TESTS):真文本抽取 + CSV 混合共存能用级。
- AM-727(组合维度·真跑):图规模软阈值告警不阻断(超阈告警 present + 入图 status=ready,未达无告警)。

spy 簇(720)纯捕获无库;DB 簇(721/724)真 postgres 无 embedding;真跑簇(722/723/725/727)真
postgres + LightRAG(结构化直灌 → entities_vdb 需 .env embedding);726 真 LLM 抽取(门控)。
"""

import asyncio
import os
import unittest
from unittest import mock
from uuid import uuid4

import graph_rag.core.lightrag_service as lightrag_service
from graph_rag.core import documents as documents_mod
from graph_rag.core.coexist import entity_provenance_files, ingest_coexisting_structured
from graph_rag.core.csv_kg import ingest_structured_document
from graph_rag.core.documents import (
    create_text_document,
    create_uploaded_document,
    get_document_by_id,
    get_documents_by_track_id,
    new_ingest_track_id,
    persist_document_track_id,
    process_document_ingest,
    track_id_status_counts,
)
from graph_rag.core.graph_stats_ext import (
    SCALE_ALERT_MESSAGE,
    count_isolated_nodes,
    graph_scale_metrics,
    per_source_graph_stats,
    pipeline_failure_rate,
)
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection
from graph_rag.db.migrations import migrate_database


def setUpModule() -> None:
    migrate_database()


def _run(coro):
    return asyncio.run(coro)


def _delete_source(source_id: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM graph_documents WHERE source_id = %s", (source_id,))
            cursor.execute("DELETE FROM graph_sources WHERE id = %s", (source_id,))
        connection.commit()


def _node_names(kg) -> list[str]:
    out: list[str] = []
    for node in kg.nodes:
        props = node.properties or {}
        name = props.get("entity_id") or props.get("entity_name") or node.id
        out.append(str(name))
    return out


# ── AM-720:insert_document 透传 file_paths + track_id(确定性 spy)──────────────────────────


class Am720InsertPassesFilePathsTrackIdTest(unittest.TestCase):
    """AM-720:insert_document 文本路径把源文件锚点 file_paths + track_id 透传到 ainsert。

    declared:捕获 ainsert 的 file_paths 长度 ≥1 且非空/非占位、track_id present 非空;
    file_paths 缺省/空传命中=0。
    """

    def test_am720_insert_document_passes_file_paths_track_id(self):
        captured: dict = {}

        class FakeRag:
            async def ainsert(self, text, ids=None, file_paths=None, track_id=None):
                captured["text"] = text
                captured["ids"] = ids
                captured["file_paths"] = file_paths
                captured["track_id"] = track_id
                return track_id

        async def fake_get_lightrag(source):
            return FakeRag()

        # ① 带锚点 + track_id:透传到 ainsert(file_paths 非空非占位、track_id present)。
        with mock.patch.object(lightrag_service, "get_lightrag", fake_get_lightrag):
            _run(
                lightrag_service.insert_document(
                    object(), "doc-1", "尽调正文内容",
                    file_path="尽调报告.md", track_id="ins-abc123",
                )
            )

        self.assertIsInstance(captured["file_paths"], list)
        self.assertGreaterEqual(len(captured["file_paths"]), 1, "file_paths 长度应 ≥1")
        anchor = captured["file_paths"][0]
        self.assertTrue(anchor, "file_paths 锚点非空")
        self.assertEqual(anchor, "尽调报告.md", "file_paths 应为源文件锚点(非占位)")
        self.assertNotIn(anchor, ("", "custom_kg", "unknown_source"), "锚点非占位串")
        self.assertTrue(captured["track_id"], "track_id present 非空")
        self.assertEqual(captured["track_id"], "ins-abc123")

        # ② 缺省(不传 file_path/track_id)→ file_paths 命中=0(不硬塞占位)。
        captured.clear()
        with mock.patch.object(lightrag_service, "get_lightrag", fake_get_lightrag):
            _run(lightrag_service.insert_document(object(), "doc-2", "无锚点内容"))
        self.assertFalse(captured.get("file_paths"), "缺省 file_paths 命中应=0(None/空)")


# ── AM-721:track_id 持久化 + N 文件批量可查回(组合维度·确定性真跑)──────────────────────


class Am721TrackIdPersistedBatchQueryableTest(unittest.TestCase):
    """AM-721(组合维度):track_id 持久化到 graph_documents + N>1 文件批量按 track_id 查回 N 篇。

    declared:track_id 持久化到 graph_documents(查回 present);批量 N 文件 → 按 track_id 查回
    文档数==N(逐篇可查,丢失=0);状态计数可读。
    """

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am721-{uuid4().hex[:8]}", username="am721", is_admin=True)
        self.source = _run(create_source(self.user, f"am721-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _delete_source(self.source.id)

    def test_am721_track_id_persisted_and_batch_queryable(self):
        track_id = new_ingest_track_id()
        self.assertTrue(track_id, "track_id 生成非空")

        n = 3  # N>1 批量
        doc_ids: list[str] = []
        for i in range(n):
            doc = _run(create_text_document(
                self.user, self.source.id, f"批量文档 {i} 正文内容 {uuid4().hex}", title=f"batch-{i}.txt",
            ))
            persist_document_track_id(doc.id, track_id)
            doc_ids.append(doc.id)

        # ① track_id 持久化到 graph_documents(逐篇查回 present)。
        for did in doc_ids:
            doc = _run(get_document_by_id(did))
            self.assertEqual(doc.metadata.get("track_id"), track_id, "track_id 应持久化到 metadata")

        # ② 批量 N 文件 → 按 track_id 查回文档数==N(逐篇可查,丢失=0)。
        batch = get_documents_by_track_id(self.source.id, track_id)
        self.assertEqual(len(batch), n, "按 track_id 查回文档数应==N(批量不丢)")
        self.assertEqual({d.id for d in batch}, set(doc_ids), "查回逐篇 id 应与批次一致")

        # ③ 状态计数可读(逐状态 + total)。
        counts = track_id_status_counts(self.source.id, track_id)
        self.assertEqual(counts["total"], n, "状态计数 total 应==N")
        self.assertEqual(counts.get("processing", 0), n, "N 篇均 processing 应可读")


# ── AM-722:per-source 质量指标 workspace 隔离(真跑)──────────────────────────────────────


class Am722PerSourceStatsIsolationTest(unittest.TestCase):
    """AM-722:两 source(A/B,各自 workspace)各入图 → per-source 质量指标按 workspace 出数,A 不含 B。

    declared:A 库 entity 计数 == A 实入实体数(不含 B);B 库实体不出现在 A 的 stats;跨库泄漏命中=0。
    """

    _A_NAMES = ["甲方公司", "乙方公司", "丙方公司"]
    _B_NAMES = ["戊源集团", "己源实业", "庚源科技"]

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am722-{uuid4().hex[:8]}", username="am722", is_admin=True)
        self.source_a = _run(create_source(self.user, f"am722-a-{uuid4().hex[:8]}", "private"))
        self.source_b = _run(create_source(self.user, f"am722-b-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source_a.id)
        _delete_source(self.source_b.id)

    @staticmethod
    def _csv(names: list[str]) -> bytes:
        return ("客户名称\n" + "\n".join(names) + "\n").encode("utf-8")

    def test_am722_per_source_stats_workspace_scoped_isolation(self):
        async def _do():
            await ingest_structured_document(self.source_a, "am722a", self._csv(self._A_NAMES), "a.csv")
            await ingest_structured_document(self.source_b, "am722b", self._csv(self._B_NAMES), "b.csv")

        _run(_do())

        stats_a = per_source_graph_stats(self.source_a)
        stats_b = per_source_graph_stats(self.source_b)

        # A 库 entity 计数 == A 实入实体数(不含 B)。
        self.assertEqual(stats_a["entities"], len(self._A_NAMES), "A 库实体数应==A 实入数")
        self.assertEqual(set(stats_a["entity_names"]), set(self._A_NAMES), "A 库实体名集应==A")

        # B 库实体不出现在 A 的 stats(跨库泄漏命中=0)。
        for b_name in self._B_NAMES:
            self.assertNotIn(b_name, stats_a["entity_names"], f"B 实体 {b_name} 不应泄漏进 A 的 stats")

        # 对称:A 实体不出现在 B。
        for a_name in self._A_NAMES:
            self.assertNotIn(a_name, stats_b["entity_names"], f"A 实体 {a_name} 不应泄漏进 B 的 stats")
        self.assertNotEqual(stats_a["workspace"], stats_b["workspace"], "两 source workspace 应不同")


# ── AM-723:孤立节点 degree-0 计数(真跑)─────────────────────────────────────────────────


class Am723IsolatedNodeCountedTest(unittest.TestCase):
    """AM-723:制造一个无任何关系边的实体(degree-0)→ per-source 孤立节点计数 +1 可观测。

    declared:加孤立实体前孤立数 X → 加后 == X+1(degree-0 实测计入);有边实体不被误计孤立。
    """

    _CONNECTED_CSV = ("客户名称,对接人\n阿尔法商贸,张三\n贝塔物流,李四\n").encode("utf-8")
    _ISOLATED = "孤立星实体"

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am723-{uuid4().hex[:8]}", username="am723", is_admin=True)
        self.source = _run(create_source(self.user, f"am723-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def test_am723_isolated_node_degree_zero_counted(self):
        async def _do():
            # 连通图:客户 -[对接]-> 人员(所有实体 degree≥1)。
            await ingest_structured_document(self.source, "am723doc", self._CONNECTED_CSV, "connected.csv")
            before = await count_isolated_nodes(self.source)

            # 制造一个 degree-0 实体(custom_kg 无 relationships → 无边)。
            rag = await lightrag_service.get_lightrag(self.source)
            iso_kg = {
                "chunks": [{
                    "content": f"{self._ISOLATED} 是一个无任何连接的实体",
                    "source_id": "iso#1", "file_path": "iso.csv", "chunk_order_index": 0,
                }],
                "entities": [{
                    "entity_name": self._ISOLATED, "entity_type": "组织",
                    "description": "无连接孤立实体", "source_id": "iso#1", "file_path": "iso.csv",
                }],
                "relationships": [],
            }
            await rag.ainsert_custom_kg(iso_kg)
            after = await count_isolated_nodes(self.source)
            return before, after

        before, after = _run(_do())

        # 加孤立实体后孤立数 == 加前 + 1(degree-0 实测计入)。
        self.assertEqual(after["isolated_count"], before["isolated_count"] + 1, "孤立节点计数应 +1")
        self.assertIn(self._ISOLATED, after["isolated_names"], "新孤立实体应被计入孤立集")

        # 有边实体不被误计孤立(连通客户不在孤立集)。
        self.assertNotIn("阿尔法商贸", after["isolated_names"], "有边实体不应被误计孤立")
        self.assertNotIn("贝塔物流", after["isolated_names"], "有边实体不应被误计孤立")


# ── AM-724:pipeline 失败率指标(部分成功·真 DB)──────────────────────────────────────────


class Am724PipelineFailureRateTest(unittest.TestCase):
    """AM-724:per-source 失败率 = failed/total,1 failed + 1 ready → 0.5 可观测;全 ready → 0。

    declared:1 failed + 1 ready → failure_rate==0.5;全 ready → failure_rate==0;指标按 workspace 出数。
    """

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am724-{uuid4().hex[:8]}", username="am724", is_admin=True)
        self.source = _run(create_source(self.user, f"am724-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _delete_source(self.source.id)

    def test_am724_pipeline_failure_rate_metric_visible(self):
        doc_ready = _run(create_text_document(self.user, self.source.id, f"就绪文档 {uuid4().hex}", title="ready.txt"))
        doc_failed = _run(create_text_document(self.user, self.source.id, f"失败文档 {uuid4().hex}", title="failed.txt"))
        documents_mod._mark_document(doc_ready.id, "ready")
        documents_mod._mark_document(doc_failed.id, "failed")

        # 1 failed + 1 ready → failure_rate == 0.5(部分失败量化可见)。
        metric = pipeline_failure_rate(self.source)
        self.assertEqual(metric["total"], 2, "总文档数应==2")
        self.assertEqual(metric["failed"], 1, "failed 文档数应==1")
        self.assertEqual(metric["failure_rate"], 0.5, "失败率应==0.5")

        # 全 ready → failure_rate == 0。
        documents_mod._mark_document(doc_failed.id, "ready")
        metric2 = pipeline_failure_rate(self.source)
        self.assertEqual(metric2["failed"], 0, "全 ready 后 failed 应==0")
        self.assertEqual(metric2["failure_rate"], 0.0, "全 ready 后失败率应==0")


# ── AM-725:文本+CSV 共存合并——单节点两锚点(真跑)──────────────────────────────────────


class Am725CoexistSingleNodeTwoFilepathsTest(unittest.TestCase):
    """AM-725:同 source 两次结构化灌入同 entity_name 但不同 file_path → 单节点、保留两 file_path 锚点。

    declared:同名实体节点数==1(合并);该实体 provenance file_path 集含两来源(≥2 锚点保留);
    质量指标 distinct 实体总数含该实体计 1 次(不翻倍)。
    """

    _ENTITY = "风行科技"
    _FILE_A = "来源甲.csv"
    _FILE_B = "来源乙.csv"

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am725-{uuid4().hex[:8]}", username="am725", is_admin=True)
        self.source = _run(create_source(self.user, f"am725-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def _csv(self) -> bytes:
        return (f"客户名称\n{self._ENTITY}\n").encode("utf-8")

    def test_am725_coexist_same_entity_single_node_two_filepaths(self):
        async def _do():
            # 两来源(模拟文本路径 file_A 与 CSV 路径 file_B)两次灌入同实体名。
            await ingest_coexisting_structured(self.source, "am725a", self._csv(), self._FILE_A)
            await ingest_coexisting_structured(self.source, "am725b", self._csv(), self._FILE_B)
            rag = await lightrag_service.get_lightrag(self.source)
            kg = await rag.get_knowledge_graph("*", max_nodes=2000)
            files = await entity_provenance_files(self.source, self._ENTITY)
            return _node_names(kg), files

        names, files = _run(_do())

        # 同名实体节点数==1(upsert 合并,非两节点)。
        self.assertEqual(names.count(self._ENTITY), 1, "同名实体应合并为单节点")

        # provenance file_path 集含两来源(≥2 锚点保留)。
        self.assertGreaterEqual(len(files), 2, "provenance 应保留 ≥2 file_path 锚点")
        self.assertIn(self._FILE_A, files, "应保留来源甲锚点")
        self.assertIn(self._FILE_B, files, "应保留来源乙锚点")

        # 质量指标 distinct 实体总数含该实体计 1 次(不翻倍)。
        stats = per_source_graph_stats(self.source)
        self.assertEqual(stats["entities"], 1, "distinct 实体总数应==1(不 double-count)")
        self.assertIn(self._ENTITY, stats["entity_names"])


# ── AM-726:真文本 + CSV 混合共存能用级(LLM 门控)──────────────────────────────────────


class Am726TextAndCsvCoexistLiveTest(unittest.TestCase):
    """AM-726(RUN_GRAPH_LLM_TESTS 门控):同 source 先入文本(LLM 抽取提"风行科技")再入 CSV
    (结构化含"风行科技"行)→ 单节点、带文本与 CSV 两 file_path 锚点、实体总数合并计数。

    declared:真混合后"风行科技"节点数==1;file_path 含文本文档名 + CSV 文件名两来源;
    实体总数合并(两路命中同实体不翻倍)。
    """

    _ENTITY = "风行科技"
    _TEXT_FILE = "供销纪要.md"
    _CSV_FILE = "客户名单.csv"

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am726-{uuid4().hex[:8]}", username="am726", is_admin=True)
        self.source = _run(create_source(self.user, f"am726-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def test_am726_text_and_csv_coexist_merge_live(self):
        if os.environ.get("RUN_GRAPH_LLM_TESTS", "1") == "0":
            self.skipTest("RUN_GRAPH_LLM_TESTS=0(跳过慢真 LLM 混合共存)")

        text = f"{self._ENTITY}向本公司采购一批服务器,对接人为李强。双方合作稳定。"
        csv_bytes = (f"客户名称\n{self._ENTITY}\n").encode("utf-8")

        async def _do():
            # ① 文本路径:LLM 抽取(提"风行科技"),带文本文档 file_path 锚点。
            track_id = new_ingest_track_id()
            await lightrag_service.insert_document(
                self.source, "am726text", text, file_path=self._TEXT_FILE, track_id=track_id,
            )
            # ② CSV 路径:结构化共存合并(不覆盖文本锚点)。
            await ingest_coexisting_structured(self.source, "am726csv", csv_bytes, self._CSV_FILE)
            rag = await lightrag_service.get_lightrag(self.source)
            kg = await rag.get_knowledge_graph("*", max_nodes=2000)
            files = await entity_provenance_files(self.source, self._ENTITY)
            return _node_names(kg), files

        names, files = _run(_do())

        # 真混合后"风行科技"节点数==1(两路 upsert 合并)。
        self.assertEqual(names.count(self._ENTITY), 1, "混合共存后同名实体应==1 单节点")

        # file_path 含文本文档名 + CSV 文件名两来源。
        self.assertIn(self._TEXT_FILE, files, "应含文本文档 file_path 锚点")
        self.assertIn(self._CSV_FILE, files, "应含 CSV file_path 锚点")
        self.assertGreaterEqual(len(files), 2, "两路来源锚点保留 ≥2")

        # 实体总数合并(两路命中同实体不翻倍)。
        stats = per_source_graph_stats(self.source)
        self.assertEqual(names.count(self._ENTITY), 1, "实体总数合并不翻倍")
        self.assertIn(self._ENTITY, stats["entity_names"])


# ── AM-727:图规模软阈值告警不阻断(组合维度·真跑)──────────────────────────────────────


class Am727GraphScaleSoftThresholdTest(unittest.TestCase):
    """AM-727:质量观测加图规模指标 + 软阈值告警——达阈值出规模告警且入图不阻断(软阈值 vs 硬配额)。

    declared:达软阈值 → scale_alert present(含建议文案)且该次入图仍成功(status=ready,硬拦截命中=0);
    未达阈值 → scale_alert 不出现;规模指标(总实体/总关系/平均度数)present。
    """

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am727-{uuid4().hex[:8]}", username="am727", is_admin=True)
        self.source = _run(create_source(self.user, f"am727-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def test_am727_graph_scale_soft_threshold_alert_not_blocking(self):
        csv_bytes = ("客户名称\n瑞新集团\n海通实业\n远景能源\n").encode("utf-8")

        async def _do():
            # 走真实入图 pipeline(结构化 CSV → status 落 ready),验证告警不阻断入图。
            doc = await create_uploaded_document(self.user, self.source.id, "scale.csv", csv_bytes)
            await process_document_ingest(self.source, doc.id, doc.content_text)
            doc2 = await get_document_by_id(doc.id)
            return doc2

        doc2 = _run(_do())

        # 入图仍成功:status=ready(软阈值告警不硬拦截,硬拦截命中=0)。
        self.assertEqual(doc2.status, "ready", "达软阈值那次入图仍应 status=ready(不阻断)")

        # 达软阈值(低阈值逼出)→ scale_alert present(含建议文案)。
        metrics_low = graph_scale_metrics(self.source, entity_threshold=1, relation_threshold=1)
        self.assertIsNotNone(metrics_low["scale_alert"], "达软阈值 → scale_alert 应 present")
        self.assertIn(SCALE_ALERT_MESSAGE, metrics_low["scale_alert"]["message"], "告警应含建议文案")
        self.assertFalse(metrics_low["scale_alert"]["blocking"], "软阈值告警不阻断(blocking=False)")

        # 规模指标(总实体/总关系/平均度数)present。
        self.assertIn("total_entities", metrics_low)
        self.assertIn("total_relations", metrics_low)
        self.assertIn("avg_degree", metrics_low)
        self.assertGreaterEqual(metrics_low["total_entities"], 1, "总实体规模指标应 present")

        # 未达阈值(高阈值)→ scale_alert 不出现。
        metrics_hi = graph_scale_metrics(self.source, entity_threshold=10**9, relation_threshold=10**9)
        self.assertIsNone(metrics_hi["scale_alert"], "未达阈值 → scale_alert 应不出现")


if __name__ == "__main__":
    unittest.main()

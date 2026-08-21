"""Feature 012 · GraphRAG 领域建图 · T4 簇(增量入图,考卷 specs/012-graphrag-domain-graphing/
acceptance-manifest.md AM-716/717/718/719,MANIFEST-LOCK 02d55526fd948dea)。

G-7 心脏(FR-332/333/334/335 / AC-8/9/10):CSV 追加/更新走 upsert 增量(非整档重建)——

- AM-716(组合维度·真跑):追加 K 新行 → 原 N 实体不变 + 无重复节点 + 追加期不触 archive/整档 delete
  (增量合并,非全库重建)。
- AM-717(组合维度·真跑):行更新 re-upsert 幂等单节点——同 entity_name 更新→仍单节点、属性更新、
  重复执行不增副本。
- AM-718(真跑):行删除 provenance——独占本 CSV 可回收(实体 -1)vs 跨源共享不擅删(保留 + needs_curation)。
  provenance 真断:get_entity_info().graph_data["file_path"] 按 GRAPH_FIELD_SEP 拆多来源集。
- AM-719(确定性 spy):增量 vs 全量重建边界——增量走 upsert 不 delete;全量重建才 delete 旧 + 重灌。

真跑簇(716/717/718)真 postgres + LightRAG(ainsert_custom_kg 直灌 + adelete_by_entity,需 .env
embedding);确定性簇(719)FakeRag spy 断路径分明。
"""

import asyncio
import unittest
from unittest import mock
from uuid import uuid4

import graph_rag.core.lightrag_service as lightrag_service
from graph_rag.core.csv_kg import TYPE_CUSTOMER, ingest_structured_document
from graph_rag.core.incremental import (
    add_entity_provenance,
    append_rows,
    delete_row_entity,
    rebuild_document,
)
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection
from graph_rag.db.migrations import migrate_database


def setUpModule() -> None:
    # 012 迁移:graph_documents.file_type CHECK 扩 csv/xlsx(幂等)。真跑簇建 source 需库就绪。
    migrate_database()


def _run(coro):
    return asyncio.run(coro)


def _delete_source(source_id: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM graph_documents WHERE source_id = %s", (source_id,))
            cursor.execute("DELETE FROM graph_sources WHERE id = %s", (source_id,))
        connection.commit()


def _nodes(kg) -> list[tuple[str, str, str]]:
    """KnowledgeGraph → [(entity_name, entity_type, file_path)]。"""
    out: list[tuple[str, str, str]] = []
    for node in kg.nodes:
        props = node.properties or {}
        name = props.get("entity_id") or props.get("entity_name")
        if name is None and node.labels:
            name = node.labels[0]
        out.append((str(name), props.get("entity_type"), props.get("file_path")))
    return out


# ── AM-716:追加行增量 · 原实体不变 + 无重复(真跑)───────────────────────────────────────


class Am716AppendIncrementalTest(unittest.TestCase):
    """AM-716(真跑):CSV 入图后追加 K 新行 → 原 N 实体计数不变、无重复节点、追加期不触整档重建。

    declared:追加后 distinct 主实体数==N+K;原 N 实体 entity_name 集合仍在(丢失=0);
    同名重复节点数=0;追加期间 archive_document/整档 delete 调用=0(非重建)。
    """

    _FILENAME = "am716_customers.csv"
    _INITIAL = ["风行科技", "蓝海物流", "锐进机械", "鼎盛电子", "恒通贸易"]  # N=5
    _APPEND = ["星海资本", "长风能源", "云图数据"]  # K=3

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am716-{uuid4().hex[:8]}", username="am716", is_admin=True)
        self.source = _run(create_source(self.user, f"am716-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def _csv_bytes(self, names: list[str], start: int = 0) -> bytes:
        lines = ["客户名称,对接人,所属行业"]
        for i, name in enumerate(names):
            lines.append(f"{name},对接人{start + i},行业{(start + i) % 5}")
        return ("\n".join(lines) + "\n").encode("utf-8")

    def test_am716_append_rows_incremental_no_rebuild(self):
        n = len(self._INITIAL)
        k = len(self._APPEND)
        self.assertGreaterEqual(n, 5, "declared 初始 N≥5 行")
        self.assertGreaterEqual(k, 1, "declared 追加 K≥1 行")

        # 追加期计数器:整档 delete(delete_document)/archive 调用=0 → 非重建。
        delete_calls: list = []
        archive_calls: list = []
        real_delete = lightrag_service.delete_document

        async def spy_delete(source, document_id):
            delete_calls.append(document_id)
            return await real_delete(source, document_id)

        async def _do():
            # 初始入图 N 行。
            await ingest_structured_document(self.source, "am716doc", self._csv_bytes(self._INITIAL), self._FILENAME)
            rag = await lightrag_service.get_lightrag(self.source)
            kg0 = await rag.get_knowledge_graph("*", max_nodes=4000)
            initial_customers = {name for name, etype, _ in _nodes(kg0) if etype == TYPE_CUSTOMER}

            # 追加 K 新行(增量 upsert 路径)——spy 整档 delete/archive 不被触发。
            with mock.patch.object(lightrag_service, "delete_document", spy_delete), \
                    mock.patch("graph_rag.core.documents.archive_document",
                               side_effect=lambda *a, **k: archive_calls.append(a)):
                await append_rows(self.source, "am716doc2", self._csv_bytes(self._APPEND, start=n), self._FILENAME)

            kg1 = await rag.get_knowledge_graph("*", max_nodes=4000)
            return initial_customers, _nodes(kg1)

        initial_customers, nodes_after = _run(_do())

        # 初始 N 客户各成一实体。
        self.assertEqual(initial_customers, set(self._INITIAL), "初始 N 客户应各成一实体")

        customer_names = [name for name, etype, _ in nodes_after if etype == TYPE_CUSTOMER]

        # 追加后 distinct 主实体数==N+K。
        distinct_customers = set(customer_names)
        self.assertEqual(distinct_customers, set(self._INITIAL) | set(self._APPEND), "追加后客户集应==N+K")
        self.assertEqual(len(distinct_customers), n + k, "distinct 主实体数应==N+K")

        # 原 N 实体 entity_name 集合仍在(丢失=0,非重建跑丢老实体)。
        for name in self._INITIAL:
            self.assertIn(name, distinct_customers, f"原实体 {name} 应仍在(增量不丢老实体)")

        # 同名重复节点数=0(upsert 单节点,无副本)。
        self.assertEqual(len(customer_names), len(distinct_customers), "同名重复节点数应=0")

        # 追加期间 archive_document/整档 delete 调用=0(非重建)。
        self.assertEqual(len(delete_calls), 0, "增量追加期整档 delete 调用应=0(非重建)")
        self.assertEqual(len(archive_calls), 0, "增量追加期 archive_document 调用应=0(非重建)")


# ── AM-717:行更新 re-upsert · 幂等单节点(真跑)─────────────────────────────────────────


class Am717RowUpdateIdempotentTest(unittest.TestCase):
    """AM-717(真跑):更新一行(同客户名/行键,属性变更)→ re-upsert 覆盖属性、不产生第二个同名节点;
    重复执行同一更新 batch(幂等)→ 仍单节点、无累积副本。

    declared:更新后该 entity_name 节点数==1(无第二节点);实体属性已反映更新值;
    重复 upsert 后节点数仍==1(重复执行幂等,无累积重复)。
    """

    _FILENAME = "am717_customer.csv"
    _CUSTOMER = "风行科技"

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am717-{uuid4().hex[:8]}", username="am717", is_admin=True)
        self.source = _run(create_source(self.user, f"am717-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def _csv_bytes(self, status: str) -> bytes:
        # 合作状态 = 属性列(客户实体 description 由属性合成 → 更新可观测)。
        return (f"客户名称,合作状态\n{self._CUSTOMER},{status}\n").encode("utf-8")

    def _count_nodes(self, nodes, name: str) -> int:
        return sum(1 for n, _etype, _fp in nodes if n == name)

    def test_am717_row_update_reupsert_idempotent_single_node(self):
        async def _do():
            # 初始入图:合作状态=洽谈中。
            await ingest_structured_document(self.source, "am717doc", self._csv_bytes("洽谈中"), self._FILENAME)
            rag = await lightrag_service.get_lightrag(self.source)

            # 更新同行键(合作状态 洽谈中 → 已签约)re-upsert。
            await append_rows(self.source, "am717doc", self._csv_bytes("已签约"), self._FILENAME)
            kg1 = await rag.get_knowledge_graph("*", max_nodes=2000)
            info1 = await rag.get_entity_info(self._CUSTOMER)

            # 重复执行同一更新 batch(幂等)。
            await append_rows(self.source, "am717doc", self._csv_bytes("已签约"), self._FILENAME)
            kg2 = await rag.get_knowledge_graph("*", max_nodes=2000)
            return _nodes(kg1), info1, _nodes(kg2)

        nodes1, info1, nodes2 = _run(_do())

        # 更新后该 entity_name 节点数==1(无第二节点)。
        self.assertEqual(self._count_nodes(nodes1, self._CUSTOMER), 1, "更新后同名节点数应==1(无第二节点)")

        # 实体属性已反映更新值(description 含新状态"已签约",不含旧"洽谈中")。
        description = str((info1.get("graph_data") or {}).get("description") or "")
        self.assertIn("已签约", description, "实体属性应反映更新值(已签约)")
        self.assertNotIn("洽谈中", description, "旧属性值应被覆盖(不残留洽谈中)")

        # 重复 upsert 后节点数仍==1(重复执行幂等,无累积重复)。
        self.assertEqual(self._count_nodes(nodes2, self._CUSTOMER), 1, "重复 upsert 后节点数仍应==1(幂等)")


# ── AM-718:行删除 provenance · 独占可回收 + 共享不擅删(真跑)────────────────────────────


class Am718RowDeleteProvenanceTest(unittest.TestCase):
    """AM-718(真跑):删行实体 provenance 独占本 CSV → adelete_by_entity 回收(实体 -1);
    跨源共享(另有来源贡献)→ 不擅删,返回归治理需人审标记。

    declared:独占实体删后 distinct 实体数 -1(该 entity_name 不再存在);
    共享实体删请求 → 该 entity_name 仍存在(保留)+ 响应含 needs_curation/shared 标记 present。

    provenance 真断:LightRAG 文本抽取按 GRAPH_FIELD_SEP 累积一实体的多来源 file_path
    (operate.py:1427);此处以 add_entity_provenance 复刻"另一来源贡献"的真实多来源状态,
    delete_row_entity 读 get_entity_info().graph_data["file_path"] 拆分判独占/共享(真断,非收窄)。
    """

    _FILENAME = "am718_customers.csv"
    _EXCLUSIVE = "独占集团"      # provenance 仅本 CSV → 可回收
    _SHARED = "共享集团"        # 另有来源(会议纪要)贡献 → 不擅删
    _OTHER_SOURCE = "会议纪要.txt"

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am718-{uuid4().hex[:8]}", username="am718", is_admin=True)
        self.source = _run(create_source(self.user, f"am718-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def _csv_bytes(self) -> bytes:
        return (
            "客户名称,所属行业\n"
            f"{self._EXCLUSIVE},高端制造\n"
            f"{self._SHARED},国际贸易\n"
        ).encode("utf-8")

    def test_am718_row_delete_provenance_exclusive_vs_shared(self):
        async def _do():
            await ingest_structured_document(self.source, "am718doc", self._csv_bytes(), self._FILENAME)
            rag = await lightrag_service.get_lightrag(self.source)

            # 共享集团 provenance 跨源:另有来源(会议纪要.txt)贡献该实体(真实多来源 file_path)。
            files = await add_entity_provenance(self.source, self._SHARED, self._OTHER_SOURCE)

            kg_before = await rag.get_knowledge_graph("*", max_nodes=2000)
            before_names = {name for name, _e, _f in _nodes(kg_before)}

            # 独占实体删(provenance 仅本 CSV)→ 可回收。
            excl_result = await delete_row_entity(self.source, self._EXCLUSIVE, owning_file_path=self._FILENAME)
            kg_mid = await rag.get_knowledge_graph("*", max_nodes=2000)
            mid_names = {name for name, _e, _f in _nodes(kg_mid)}

            # 共享实体删(provenance 跨源)→ 不擅删。
            shared_result = await delete_row_entity(self.source, self._SHARED, owning_file_path=self._FILENAME)
            kg_after = await rag.get_knowledge_graph("*", max_nodes=2000)
            after_names = {name for name, _e, _f in _nodes(kg_after)}

            return files, before_names, excl_result, mid_names, shared_result, after_names

        files, before_names, excl_result, mid_names, shared_result, after_names = _run(_do())

        # 共享集团 provenance 真为多来源(本 CSV + 会议纪要),独占集团只本 CSV。
        self.assertIn(self._FILENAME, files)
        self.assertIn("会议纪要.txt", files)
        self.assertGreaterEqual(len(files), 2, "共享实体应有 ≥2 来源 provenance(跨源真实)")

        # ── 独占实体:可回收(实体计数 -1,该 entity_name 不再存在)。
        self.assertTrue(excl_result["deleted"], "独占实体应被回收")
        self.assertFalse(excl_result["shared"], "独占实体 shared 标记应为 False")
        self.assertIn(self._EXCLUSIVE, before_names, "删前独占实体应在图中")
        self.assertNotIn(self._EXCLUSIVE, mid_names, "删后独占实体应不再存在")
        self.assertEqual(len(mid_names), len(before_names) - 1, "独占实体删后 distinct 实体数应 -1")

        # ── 共享实体:不擅删(保留 + needs_curation/shared 标记 present)。
        self.assertFalse(shared_result["deleted"], "共享实体不应被擅删")
        self.assertTrue(shared_result["shared"], "共享实体 shared 标记应 present 且为 True")
        self.assertTrue(shared_result["needs_curation"], "共享实体应带 needs_curation 标记(归治理人审)")
        self.assertIn(self._SHARED, after_names, "共享实体删请求后应仍存在(保留)")


# ── AM-719:增量 vs 全量重建边界 · spy 路径分明(确定性)──────────────────────────────────


class Am719IncrementalVsRebuildBoundaryTest(unittest.TestCase):
    """AM-719(确定性 spy):增量路径 append/upsert 不触 archive/整档 delete(不删旧);
    全量重建路径 archive+重 ingest 触发删旧重灌。两路语义不混。

    declared:增量路径 archive/整档 delete 调用=0(不删旧);全量重建路径 delete_document 调用 ≥1
    (删旧)+ 重 ingest 调用 ≥1;两路径可区分。
    """

    _CSV = (
        "客户名称,对接人,所属行业\n"
        "风行科技,李强,信息技术\n"
        "蓝海物流,王敏,仓储物流\n"
    ).encode("utf-8")

    def test_am719_incremental_vs_full_rebuild_boundary(self):
        insert_calls: list = []
        delete_calls: list = []

        class FakeRag:
            async def ainsert_custom_kg(self, custom_kg, full_doc_id=None):
                insert_calls.append(custom_kg)

            async def adelete_by_doc_id(self, doc_id):
                delete_calls.append(doc_id)

        async def fake_get_lightrag(source):
            return FakeRag()

        # ── 增量路径:append_rows → 只 upsert(ainsert_custom_kg),不触整档 delete。
        with mock.patch.object(lightrag_service, "get_lightrag", fake_get_lightrag):
            _run(append_rows(object(), "incdoc", self._CSV, "inc.csv"))

        incremental_inserts = len(insert_calls)
        incremental_deletes = len(delete_calls)

        # 增量路径 archive/整档 delete 调用=0(不删旧)。
        self.assertEqual(incremental_deletes, 0, "增量路径整档 delete 调用应=0(不删旧)")
        self.assertGreaterEqual(incremental_inserts, 1, "增量路径应走 upsert(ainsert_custom_kg ≥1)")

        # ── 全量重建路径:rebuild_document → 先删旧(delete_document→adelete_by_doc_id)再重灌。
        insert_calls.clear()
        delete_calls.clear()
        with mock.patch.object(lightrag_service, "get_lightrag", fake_get_lightrag):
            _run(rebuild_document(object(), "rebuilddoc", self._CSV, "rebuild.csv"))

        rebuild_inserts = len(insert_calls)
        rebuild_deletes = len(delete_calls)

        # 全量重建路径 delete_document 调用 ≥1(删旧)+ 重 ingest ≥1。
        self.assertGreaterEqual(rebuild_deletes, 1, "全量重建路径 delete_document 调用应 ≥1(删旧)")
        self.assertGreaterEqual(rebuild_inserts, 1, "全量重建路径重 ingest 调用应 ≥1(重灌)")

        # 两路径可区分:增量 delete=0 vs 重建 delete≥1(语义不混)。
        self.assertNotEqual(incremental_deletes, rebuild_deletes, "增量与全量重建路径应可区分(delete 路径分明)")
        self.assertTrue(
            incremental_deletes == 0 and rebuild_deletes >= 1,
            "增量不删旧、重建才删旧——两路语义分明",
        )


if __name__ == "__main__":
    unittest.main()

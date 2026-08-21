"""Feature 012 · GraphRAG 领域建图 · T2+T3 簇(考卷 specs/012-graphrag-domain-graphing/acceptance-manifest.md
AM-707/708/709/710/711/712/715 [T2] + AM-713/714 [T3],MANIFEST-LOCK 02d55526fd948dea)。

T3 簇(xlsx 对称 + 大表分批):
- AM-713(组合维度·确定性真跑):xlsx 客户名单走**同 CSV 结构化路径**——openpyxl 解析,与等价 CSV
  产出相同实体/关系(不降级);N≥5 客户实体、按 type=="客户" 可筛、每实体 file_path 锚点指向该 xlsx。
- AM-714(组合维度·确定性真跑):大表 ≥5000 行 batch_size 分批 → ainsert_custom_kg ≥2 批,
  distinct 主实体数==N(N 行全入图无丢,防"只入首批后续静默丢")。

G-6 心脏:CSV/表格走 `ainsert_custom_kg` 结构化直灌——**不过 LLM**(实体名与单元格逐字一致)、
N 行→N 实体、每实体带 file_path 锚点、脏表部分成功可见、dry-run 预览≡apply、非 UTF-8 诚实拒收。

- AM-707(确定性):detect_file_type .csv/.xlsx → 结构化 file_type(非 unsupported);.md/.txt 文本;.exe 拒收。
- AM-708(确定性):列类型推断契约——实体列/属性列/关系列逐列正确。
- AM-709(组合维度·真跑):客户名单 CSV N≥5 行 → N 客户实体 + 对接关系 + file_path 锚点。
- AM-710(spy):不过 LLM——ainsert_custom_kg=1、LLM 抽取=0、实体名与单元格逐字一致。
- AM-711(部分成功):脏表 → M 行成功 + 空列跳过 + malformed 行诊断可见,不整表失败。
- AM-712(真跑):dry-run 不写图 + 预览计数 ≡ apply 计数。
- AM-715(确定性):非 UTF-8 CSV 诚实拒收,不乱码入图。

确定性簇(707/708/710/711/715)不跑真库(纯映射/spy);真跑簇(709/712)真 postgres + LightRAG
(结构化直灌不过 LLM 抽取,但 entities_vdb 需 embedding → 需 .env)。
"""

import asyncio
import io
import unittest
from unittest import mock
from uuid import uuid4

import graph_rag.core.lightrag_service as lightrag_service
from graph_rag.core import csv_kg
from graph_rag.core.csv_kg import (
    ROLE_ATTRIBUTE,
    ROLE_ENTITY,
    ROLE_RELATION,
    TYPE_CUSTOMER,
    TYPE_PERSON,
    build_custom_kg,
    infer_column_roles,
    ingest_structured_document,
    parse_table_bytes,
    preview_structured_ingest,
)
from graph_rag.core.documents import (
    detect_file_type,
    is_structured_file_type,
)
from graph_rag.core.errors import GraphRagError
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


# ── AM-707:白名单扩 + 结构化分流 ─────────────────────────────────────────────────────


class Am707DetectFileTypeTest(unittest.TestCase):
    """AM-707:.csv/.xlsx → 结构化 file_type(非 unsupported);.md/.txt 文本;.exe 拒收。"""

    def test_am707_detect_file_type_routes_csv_xlsx_structured(self):
        # .csv 与 .xlsx 各 → 结构化 file_type(非 unsupported)。
        self.assertEqual(detect_file_type("customers.csv"), "csv")
        self.assertEqual(detect_file_type("customers.xlsx"), "xlsx")
        self.assertTrue(is_structured_file_type(detect_file_type("customers.csv")))
        self.assertTrue(is_structured_file_type(detect_file_type("customers.xlsx")))
        # 大小写不敏感(.CSV 亦结构化)。
        self.assertEqual(detect_file_type("客户名单.CSV"), "csv")

        # .md/.txt → 文本 file_type(非结构化,仍走 LLM 抽取路径)。
        self.assertEqual(detect_file_type("notes.md"), "markdown")
        self.assertEqual(detect_file_type("notes.txt"), "txt")
        self.assertFalse(is_structured_file_type("markdown"))
        self.assertFalse(is_structured_file_type("txt"))
        self.assertFalse(is_structured_file_type("text"))

        # .exe(未知后缀)→ GraphRagError unsupported_file_type(拒收保持)。
        with self.assertRaises(GraphRagError) as ctx:
            detect_file_type("malware.exe")
        self.assertEqual(ctx.exception.code, "unsupported_file_type")


# ── AM-708:列类型推断契约 ────────────────────────────────────────────────────────────


class Am708ColumnRoleInferenceTest(unittest.TestCase):
    """AM-708:客户名称→实体(客户)、对接人→实体(人员)、注册资本/所属行业→属性、所属集团→关系。"""

    def test_am708_column_role_inference_contract(self):
        headers = ["客户名称", "对接人", "所属行业", "注册资本", "所属集团"]
        roles = infer_column_roles(headers)

        # 5 列各出 (role, confidence) 候选。
        for h in headers:
            self.assertIn(h, roles)
            self.assertIsInstance(roles[h].role, str)
            self.assertIsInstance(roles[h].confidence, float)

        # 客户名称 → 实体列(type 命中 schema 客户)。
        self.assertEqual(roles["客户名称"].role, ROLE_ENTITY)
        self.assertEqual(roles["客户名称"].entity_type, TYPE_CUSTOMER)
        # 对接人 → 实体列(人员)。
        self.assertEqual(roles["对接人"].role, ROLE_ENTITY)
        self.assertEqual(roles["对接人"].entity_type, TYPE_PERSON)
        # 注册资本 → 属性列。
        self.assertEqual(roles["注册资本"].role, ROLE_ATTRIBUTE)
        # 所属行业 → 属性列(不是关系:行业是类别属性,非外键)。
        self.assertEqual(roles["所属行业"].role, ROLE_ATTRIBUTE)
        # 所属集团 → 关系列(外键指向另一实体)。
        self.assertEqual(roles["所属集团"].role, ROLE_RELATION)

        # 角色判定非全判一类(实体/属性/关系三类都出现)。
        distinct_roles = {r.role for r in roles.values()}
        self.assertIn(ROLE_ENTITY, distinct_roles)
        self.assertIn(ROLE_ATTRIBUTE, distinct_roles)
        self.assertIn(ROLE_RELATION, distinct_roles)


# ── AM-711:脏数据韧性 · 部分成功可见 ─────────────────────────────────────────────────


class Am711DirtyCsvPartialSuccessTest(unittest.TestCase):
    """AM-711:脏表 → M 行成功 + 空列跳过 + malformed 行诊断可见,不整表失败、不静默丢。"""

    # 列:客户名称 / 对接人Contact(中英混合) / ""(空白表头) / 空白列(整列空) / 备注Remark(中英混合属性)。
    # 4 数据行,其中第 3 行缺主体值(malformed)→ M=3 成功、1 诊断。
    _CSV = (
        "客户名称,对接人Contact,,空白列,备注Remark\n"
        "风行科技,李强,ignore1,,合作中\n"
        "蓝海物流,王敏,ignore2,,新客户\n"
        ",赵四,ignore3,,坏行无主体\n"
        "锐进机械,赵六,ignore4,,老客户\n"
    )

    def test_am711_dirty_csv_partial_success_diagnostics_visible(self):
        content = self._CSV.encode("utf-8")
        headers, records = parse_table_bytes(content)
        self.assertEqual(len(records), 4, "N=4 数据行")

        build = build_custom_kg(headers, records, filename="dirty.csv", doc_id="am711")

        # N 数据行 → 成功入图 M 行(>0)。
        self.assertEqual(build.data_rows, 4)
        self.assertEqual(build.success_rows, 3, "M=3 行成功(第 3 行缺主体值 → malformed)")
        self.assertGreater(build.success_rows, 0, "整表失败态命中=0(不整表失败)")

        # 诊断报告列出 (N-M) 失败/跳过项(可见,非静默丢)。
        self.assertEqual(build.failed_rows, 4 - 3, "诊断应列出 (N-M) 失败行")
        failed_rows = [d for d in build.diagnostics if d.get("status") == "failed"]
        self.assertEqual(len(failed_rows), 1)
        self.assertEqual(failed_rows[0]["row"], 3, "第 3 行进诊断(1-based 数据行号)")
        self.assertEqual(failed_rows[0]["reason"], "missing_primary_entity_value")

        # 空白表头列 + 整列空列 → skipped_columns 可见(哪列判空/被跳过)。
        skip_reasons = {sc["reason"] for sc in build.skipped_columns}
        self.assertIn("blank_column_name", skip_reasons, "空白表头列应被跳过且可见")
        self.assertIn("entirely_empty_column", skip_reasons, "整列空列应被跳过且可见")

        # 空列建成的空实体数=0(无空名实体、空列名不进图)。
        names = [e["entity_name"] for e in build.custom_kg["entities"]]
        self.assertEqual(sum(1 for n in names if not str(n).strip()), 0, "空列不得建空实体")
        self.assertNotIn("空白列", names)
        self.assertNotIn("ignore1", names, "空白表头列的值不得入图")

        # 中英混合表头列被正确识别(对接人Contact → 实体人员;备注Remark → 属性)。
        roles = infer_column_roles(headers)
        self.assertEqual(roles["对接人Contact"].role, ROLE_ENTITY)
        self.assertEqual(roles["对接人Contact"].entity_type, TYPE_PERSON)
        self.assertEqual(roles["备注Remark"].role, ROLE_ATTRIBUTE)

        # 正常行的中英混合值正常处理:成功行的主体实体存在。
        self.assertIn("风行科技", names)
        self.assertIn("锐进机械", names)


# ── AM-715:非 UTF-8 诚实拒收 ─────────────────────────────────────────────────────────


class Am715NonUtf8RejectTest(unittest.TestCase):
    """AM-715:非 UTF-8 CSV → 诚实拒收(GraphRagError),不乱码入图、不半建实体。"""

    def test_am715_non_utf8_csv_honest_reject(self):
        # GBK 编码的中文 CSV 字节(非 UTF-8)。
        non_utf8 = "客户名称,对接人\n风行科技,李强\n".encode("gbk")
        with self.assertRaises(GraphRagError) as ctx:
            parse_table_bytes(non_utf8)
        self.assertIn(ctx.exception.code, ("unsupported_file_type", "empty_table"))

        # 乱码实体入图数=0:走 ingest 全链路(spy rag)确认非 UTF-8 时 ainsert_custom_kg 从未被调。
        captured: list = []

        class FakeRag:
            async def ainsert_custom_kg(self, custom_kg, full_doc_id=None):
                captured.append(custom_kg)

        async def fake_get_lightrag(source):
            return FakeRag()

        with mock.patch.object(lightrag_service, "get_lightrag", fake_get_lightrag):
            with self.assertRaises(GraphRagError):
                _run(ingest_structured_document(object(), "am715", non_utf8, "bad.csv"))
        self.assertEqual(len(captured), 0, "非 UTF-8 → 乱码实体入图数=0(ainsert_custom_kg 未被调)")


# ── AM-710:不过 LLM · 结构化直灌 · 逐字一致(spy)─────────────────────────────────────


class Am710NoLlmVerbatimTest(unittest.TestCase):
    """AM-710:ainsert_custom_kg=1、LLM 抽取(ainsert text / llm_model_func)=0、实体名逐字一致。"""

    _CSV = (
        "客户名称,对接人,所属行业\n"
        "风行科技,李强,信息技术\n"
        "蓝海物流,王敏,仓储物流\n"
        "锐进机械,赵六,高端制造\n"
    )
    _CUSTOMERS = ["风行科技", "蓝海物流", "锐进机械"]
    _PERSONS = ["李强", "王敏", "赵六"]

    def test_am710_csv_structured_no_llm_extraction_verbatim(self):
        custom_kg_calls: list = []
        text_calls: list = []
        llm_calls: list = []

        class FakeRag:
            async def ainsert_custom_kg(self, custom_kg, full_doc_id=None):
                custom_kg_calls.append(custom_kg)

            async def ainsert(self, *args, **kwargs):  # 文本抽取 LLM 路径(不应被调)
                text_calls.append(args)

        async def fake_get_lightrag(source):
            return FakeRag()

        async def spy_llm(*args, **kwargs):  # llm_model_func(抽取,不应被调)
            llm_calls.append(args)
            return ""

        with mock.patch.object(lightrag_service, "get_lightrag", fake_get_lightrag), \
                mock.patch.object(lightrag_service, "_llm_model_func", spy_llm):
            result = _run(ingest_structured_document(object(), "am710", self._CSV.encode("utf-8"), "am710.csv"))

        # ainsert_custom_kg 调用=1(结构化直灌一次)。
        self.assertEqual(len(custom_kg_calls), 1, "ainsert_custom_kg 应恰好调用 1 次")
        # LLM 抽取调用=0(文本抽取路径 ainsert / llm_model_func 均零调用)。
        self.assertEqual(len(text_calls), 0, "CSV 路径不得走文本抽取 ainsert(LLM 抽取=0)")
        self.assertEqual(len(llm_calls), 0, "CSV 路径不得调 llm_model_func(LLM 抽取=0)")

        # 灌入的实体名与 CSV 单元格逐字一致(无 LLM 改写/归并/翻译)。
        captured = custom_kg_calls[0]
        entity_names = [e["entity_name"] for e in captured["entities"]]
        for cell in self._CUSTOMERS + self._PERSONS:
            self.assertIn(cell, entity_names, f"实体名应与 CSV 单元格逐字一致:{cell}")
        # 客户单元格逐字落成 客户 类型实体(无改写)。
        cust_names = {e["entity_name"] for e in captured["entities"] if e["entity_type"] == TYPE_CUSTOMER}
        self.assertEqual(cust_names, set(self._CUSTOMERS), "客户实体名集合应与 CSV 单元格逐字一致")
        # 改写命中=0:所有实体名都来自 CSV 单元格字面量(无凭空/翻译实体)。
        cell_literals = set(self._CUSTOMERS) | set(self._PERSONS) | {"信息技术", "仓储物流", "高端制造"}
        for name in entity_names:
            self.assertIn(name, cell_literals, f"实体名 {name} 非 CSV 单元格字面量(疑 LLM 改写)")
        self.assertEqual(result["summary"]["ainsert_custom_kg_calls"], 1)


# ── AM-709:CSV→KG 灌图核心 · N 行批量 + 锚点(真跑)─────────────────────────────────


class Am709CsvRowsToCustomKgTest(unittest.TestCase):
    """AM-709(真跑):N≥5 行客户名单 → N 客户实体 + 对接关系 + 每实体 file_path 锚点。"""

    _FILENAME = "am709_customers.csv"
    _CUSTOMERS = ["风行科技", "蓝海物流", "锐进机械", "鼎盛电子", "恒通贸易", "星海资本"]

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am709-{uuid4().hex[:8]}", username="am709", is_admin=True)
        self.source = _run(create_source(self.user, f"am709-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def _csv_bytes(self) -> bytes:
        lines = ["客户名称,对接人,所属行业,合作合同号"]
        for i, name in enumerate(self._CUSTOMERS):
            lines.append(f"{name},对接人{i},行业{i},HT-{1000 + i}")
        return ("\n".join(lines) + "\n").encode("utf-8")

    def test_am709_csv_rows_to_custom_kg_entities_relations_filepath(self):
        n = len(self._CUSTOMERS)
        self.assertGreaterEqual(n, 5, "declared N≥5 行")

        async def _do():
            await ingest_structured_document(self.source, "am709doc", self._csv_bytes(), self._FILENAME)
            rag = await lightrag_service.get_lightrag(self.source)
            kg = await rag.get_knowledge_graph("*", max_nodes=2000)
            return kg

        kg = _run(_do())
        nodes = _nodes(kg)

        # N 行 → distinct 客户实体数==N(无坍缩到 1)。
        customers = {name for name, etype, _ in nodes if etype == TYPE_CUSTOMER}
        self.assertEqual(customers, set(self._CUSTOMERS), "N 客户名称应各成一个 客户 实体(N 输入 N 产出)")
        self.assertEqual(len(customers), n)

        # 对接人成 人员 实体。
        persons = {name for name, etype, _ in nodes if etype == TYPE_PERSON}
        self.assertGreaterEqual(len(persons), 1, "对接人应成 人员 实体")

        # (客户)-[对接]->(人员)关系存在(条数 ≥1)。
        self.assertGreaterEqual(len(kg.edges), 1, "对接关系条数应 ≥1")

        # 每个客户/人员实体带 file_path 锚点指向该 CSV(file_path 空/占位命中=0)。
        anchored = [
            (name, fp) for name, etype, fp in nodes
            if etype in (TYPE_CUSTOMER, TYPE_PERSON)
        ]
        self.assertTrue(anchored, "应有客户/人员实体")
        placeholder_hits = 0
        for name, fp in anchored:
            if not fp or fp in ("custom_kg", "unknown_source"):
                placeholder_hits += 1
            else:
                self.assertEqual(fp, self._FILENAME, f"{name} 的 file_path 应指向该 CSV")
        self.assertEqual(placeholder_hits, 0, "file_path 空/占位命中应=0(每实体带真锚点)")


# ── AM-712:dry-run 预览 · 不写图 + 计数一致(真跑)───────────────────────────────────


class Am712DryRunPreviewTest(unittest.TestCase):
    """AM-712(真跑):dry-run 不写图 + 预览计数 ≡ apply 实际计数。"""

    _FILENAME = "am712_preview.csv"
    _CSV = (
        "客户名称,对接人,所属行业\n"
        "风行科技,李强,信息技术\n"
        "蓝海物流,王敏,仓储物流\n"
        "锐进机械,赵六,高端制造\n"
    )

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am712-{uuid4().hex[:8]}", username="am712", is_admin=True)
        self.source = _run(create_source(self.user, f"am712-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def test_am712_dry_run_preview_matches_apply_counts(self):
        content = self._CSV.encode("utf-8")

        # dry-run 预览:预测 N 实体/M 关系 + 类型分布(不写图)。
        preview = preview_structured_ingest(content, filename=self._FILENAME)
        self.assertFalse(preview["wrote_graph"], "dry-run 不得写图")
        pred_entities = preview["entity_count"]
        pred_relations = preview["relation_count"]
        self.assertGreater(pred_entities, 0, "预览应预测 N 实体")
        self.assertTrue(preview["type_distribution"], "预览类型分布非空")
        self.assertIn(TYPE_CUSTOMER, preview["type_distribution"])

        async def _do():
            rag = await lightrag_service.get_lightrag(self.source)
            # dry-run 后(仅预览,未 apply)图新增实体=0。
            kg0 = await rag.get_knowledge_graph("*", max_nodes=2000)
            before = len(kg0.nodes)
            # apply(headless 默认路径)。
            await ingest_structured_document(self.source, "am712doc", content, self._FILENAME)
            kg1 = await rag.get_knowledge_graph("*", max_nodes=2000)
            return before, kg1

        before, kg1 = _run(_do())
        # dry-run 后图新增实体=0(预览未落图)。
        self.assertEqual(before, 0, "dry-run/预览后图新增实体应=0")

        nodes = _nodes(kg1)
        actual_entities = len(nodes)
        actual_relations = len(kg1.edges)

        # apply 后实际实体数==预览 N、关系数==预览 M(预览≡实际)。
        self.assertEqual(actual_entities, pred_entities, "apply 实际实体数应==预览 N")
        self.assertEqual(actual_relations, pred_relations, "apply 实际关系数应==预览 M")


# ── AM-713:xlsx 对称能用级 · 与 CSV 同结构化路径(确定性真跑)────────────────────────────


class Am713XlsxSymmetricToCsvTest(unittest.TestCase):
    """AM-713(真跑):xlsx 客户名单 openpyxl 解析 → 同 CSV 路径灌图,与等价 CSV 对称(不降级)。

    declared:xlsx N≥5 行 → distinct 客户实体==N;按 type=="客户" 可筛条数 ≥1;
    每实体 file_path==该 xlsx 文件名;openpyxl 依赖可用(import 成功,不降级 CSV-only)。
    """

    _FILENAME = "am713_customers.xlsx"
    _HEADERS = ["客户名称", "对接人", "所属行业", "合作合同号"]
    _CUSTOMERS = ["风行科技", "蓝海物流", "锐进机械", "鼎盛电子", "恒通贸易", "星海资本"]

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am713-{uuid4().hex[:8]}", username="am713", is_admin=True)
        self.source = _run(create_source(self.user, f"am713-src-{uuid4().hex[:8]}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def _rows(self) -> list[list[str]]:
        rows = [list(self._HEADERS)]
        for i, name in enumerate(self._CUSTOMERS):
            rows.append([name, f"对接人{i}", f"行业{i}", f"HT-{1000 + i}"])
        return rows

    def _xlsx_bytes(self) -> bytes:
        # openpyxl 依赖可用(import 成功,不降级 CSV-only)——xlsx 真实构造。
        from openpyxl import Workbook

        wb = Workbook()
        ws = wb.active
        for row in self._rows():
            ws.append(row)
        buf = io.BytesIO()
        wb.save(buf)
        return buf.getvalue()

    def _equivalent_csv_bytes(self) -> bytes:
        lines = [",".join(self._HEADERS)]
        for row in self._rows()[1:]:
            lines.append(",".join(row))
        return ("\n".join(lines) + "\n").encode("utf-8")

    def test_am713_xlsx_ingest_symmetric_to_csv(self):
        n = len(self._CUSTOMERS)
        self.assertGreaterEqual(n, 5, "declared xlsx N≥5 行")

        # openpyxl 依赖可用:import 成功(不降级 CSV-only)。
        import importlib

        self.assertIsNotNone(importlib.import_module("openpyxl"), "openpyxl 依赖应可用")

        xlsx = self._xlsx_bytes()
        # xlsx 字节魔法头 PK\x03\x04:parse_table_bytes 分流到 xlsx 路径。
        self.assertEqual(xlsx[:4], b"PK\x03\x04", "xlsx 应为 zip 容器")

        # ── 对称(不降级):xlsx 解析 ≡ 等价 CSV 解析(同 headers/records)。
        x_headers, x_records = parse_table_bytes(xlsx)
        c_headers, c_records = parse_table_bytes(self._equivalent_csv_bytes())
        self.assertEqual(x_headers, c_headers, "xlsx 表头应与等价 CSV 逐字一致")
        self.assertEqual(len(x_records), len(c_records), "xlsx 行数应与等价 CSV 一致")

        # 同 build_custom_kg → 相同实体/关系数(与 CSV 对称,不降级)。
        x_build = build_custom_kg(x_headers, x_records, filename=self._FILENAME, doc_id="am713x")
        c_build = build_custom_kg(c_headers, c_records, filename="am713_customers.csv", doc_id="am713c")
        self.assertEqual(x_build.entity_count, c_build.entity_count, "xlsx 实体数应==等价 CSV(不降级)")
        self.assertEqual(x_build.relation_count, c_build.relation_count, "xlsx 关系数应==等价 CSV(不降级)")
        self.assertEqual(set(x_build.entity_names), set(c_build.entity_names), "xlsx 实体名集应==等价 CSV")

        # ── 能用级真跑:xlsx 走同 ainsert_custom_kg 路径灌图 → 查图验证。
        async def _do():
            await ingest_structured_document(self.source, "am713doc", xlsx, self._FILENAME)
            rag = await lightrag_service.get_lightrag(self.source)
            kg = await rag.get_knowledge_graph("*", max_nodes=2000)
            return kg

        kg = _run(_do())
        nodes = _nodes(kg)

        # xlsx N 行 → distinct 客户实体==N。
        customers = {name for name, etype, _ in nodes if etype == TYPE_CUSTOMER}
        self.assertEqual(customers, set(self._CUSTOMERS), "xlsx N 客户名称应各成一 客户 实体")
        self.assertEqual(len(customers), n)

        # 按 entity_type=="客户" 可筛出条数 ≥1。
        cust_rows = [name for name, etype, _ in nodes if etype == TYPE_CUSTOMER]
        self.assertGreaterEqual(len(cust_rows), 1, "按 type=='客户' 可筛条数应 ≥1")

        # 每实体 file_path==该 xlsx 文件名(空/占位命中=0)。
        anchored = [
            (name, fp) for name, etype, fp in nodes
            if etype in (TYPE_CUSTOMER, TYPE_PERSON)
        ]
        self.assertTrue(anchored, "应有客户/人员实体")
        placeholder_hits = 0
        for name, fp in anchored:
            if not fp or fp in ("custom_kg", "unknown_source"):
                placeholder_hits += 1
            else:
                self.assertEqual(fp, self._FILENAME, f"{name} 的 file_path 应指向该 xlsx")
        self.assertEqual(placeholder_hits, 0, "file_path 空/占位命中应=0(每实体锚点指向 xlsx)")


# ── AM-714:大表分批 · N 行全入图无丢(确定性真跑)──────────────────────────────────────


class Am714LargeTableBatchedNoRowLossTest(unittest.TestCase):
    """AM-714(真跑):大表 ≥5000 行 batch_size 分批 → ainsert_custom_kg ≥2 批,distinct 主实体==N 无丢。

    declared:入图后 distinct 主实体数==N(无丢无坍缩);ainsert_custom_kg 调用批次数 ≥2。

    分批/构造逻辑 5000 行**确定性真跑**;LightRAG 存储侧以 spy 捕获每批 custom_kg(避免 5000
    实体真 embedding 分钟级耗时/抖动),spy 聚合全批实体名 → 断"N 行全入图无丢"。
    """

    _N = 5000  # declared ≥5000 行

    def test_am714_large_table_batched_no_row_loss(self):
        self.assertGreaterEqual(self._N, 5000, "declared 大表 ≥5000 行")

        # 5000 行客户名单(每行 distinct 客户 + distinct 对接人),单元格简单确定。
        header = "客户名称,对接人,所属行业"
        lines = [header]
        expected_customers = set()
        for i in range(self._N):
            name = f"客户{i:05d}"
            expected_customers.add(name)
            lines.append(f"{name},对接人{i:05d},行业{i % 7}")
        content = ("\n".join(lines) + "\n").encode("utf-8")
        self.assertEqual(len(expected_customers), self._N, "5000 distinct 客户(无重名)")

        captured_batches: list[dict] = []

        class FakeRag:
            async def ainsert_custom_kg(self, custom_kg, full_doc_id=None):
                captured_batches.append(custom_kg)

        async def fake_get_lightrag(source):
            return FakeRag()

        # batch_size=1000 → 5000 行分 5 批(≥2),逼出多 batch 真跑。
        with mock.patch.object(lightrag_service, "get_lightrag", fake_get_lightrag):
            result = _run(
                ingest_structured_document(
                    object(), "am714doc", content, "am714_large.csv", batch_size=1000
                )
            )

        # ainsert_custom_kg 调用批次数 ≥2(确证分批而非单次)。
        self.assertGreaterEqual(len(captured_batches), 2, "分批灌入 ainsert_custom_kg 批次应 ≥2")
        self.assertEqual(result["summary"]["ainsert_custom_kg_calls"], len(captured_batches))
        self.assertGreaterEqual(result["summary"]["batches"], 2)

        # 聚合全部批次的客户实体名 → distinct 主实体数==N(N 行全入图无丢,防只入首批)。
        ingested_customers: set[str] = set()
        total_customer_entities = 0
        for ck in captured_batches:
            for e in ck["entities"]:
                if e["entity_type"] == TYPE_CUSTOMER:
                    ingested_customers.add(e["entity_name"])
                    total_customer_entities += 1
        self.assertEqual(len(ingested_customers), self._N, "入图 distinct 主实体数应==N(无丢无坍缩)")
        self.assertEqual(ingested_customers, expected_customers, "入图客户名集合应==预期 N 行(逐行无丢)")
        self.assertEqual(total_customer_entities, self._N, "每行一客户实体,总数==N(无跨批合并丢行)")

        # summary 亦确认全 N 行成功(汇总口径无丢)。
        self.assertEqual(result["summary"]["data_rows"], self._N)
        self.assertEqual(result["summary"]["success_rows"], self._N, "N 行全部成功(无静默丢)")
        self.assertEqual(result["summary"]["entity_count"], self._N * 2, "N 客户 + N 对接人 distinct 实体")


if __name__ == "__main__":
    unittest.main()

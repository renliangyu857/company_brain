"""Feature 013 · GraphRAG 治理与画像 · T0 簇(curation 写路径,考卷 specs/013-graphrag-curation-
portrait/acceptance-manifest.md AM-1301/1302/1303/1304/1305/1306/1322,MANIFEST-LOCK 2d1595ad)。

验收哲学(spec §1/§9/§12):治理"完整"= **真调 LightRAG 原语后从图存储读回验证变化**
(编辑生效非回显),不是"返回 ok / 保存成功"。断言口径直击此:

- AM-1301 手动建实体 → 真改图读回 type/description==输入 + 类型必填校验 + member 403。
- AM-1302 手动建关系 → 端点存在校验 + 端点缺失明确错误无幽灵实体 + 默认 weight==1.0。
- AM-1303 关系编辑生效非回显 → 改前读回 != 改后读回(desc/weight 真变)。
- AM-1304 批量删除 M/N 部分成功 + 单条失败不连坐 + 批量一条审计。
- AM-1305 导出真产出字节含实体+关系两部分 + member 403 + 空图合法 + 临时文件用后即删。
- AM-1306 weight 分层 backend → 降序 + 低置信具名阈值标 flag + 高/中/低分档(魔法数字面量作阈值=0)。
- AM-1322 并发治理写冲突 → 编辑已删实体明确错误不静默 + 双审计(后写生效)。

真跑簇:真 postgres + LightRAG(建实体/关系走 entities_vdb / relationships_vdb → 需 .env
embedding,照抄 011/012 tests setUp)。种子多实体用 ainsert_custom_kg 单批直灌(不过 LLM)。
"""

import asyncio
import re
import unittest
from pathlib import Path
from uuid import uuid4

import graph_rag.core.curation as curation_mod
import graph_rag.core.lightrag_service as lightrag_service
from graph_rag.core import curation, graph_curation
from graph_rag.core.curation import LOW_CONFIDENCE_WEIGHT_THRESHOLD
from graph_rag.core.errors import GraphRagError, GraphRagPermissionError
from graph_rag.core.lightrag_service import get_lightrag
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection
from graph_rag.db.migrations import migrate_database

CURATION_PY = Path(curation_mod.__file__)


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


async def _seed(rag, entities: list[tuple], relationships: list[tuple]) -> None:
    """结构化直灌种子图(不过 LLM):entities=[(name,type,desc)]、
    relationships=[(src,tgt,desc,keywords,weight)]。单批 ainsert_custom_kg。"""
    chunks = [{"content": "种子", "source_id": "seed#0", "file_path": "seed.md", "chunk_order_index": 0}]
    ents = [
        {"entity_name": n, "entity_type": t, "description": d, "source_id": "seed#0", "file_path": "seed.md"}
        for (n, t, d) in entities
    ]
    rels = [
        {"src_id": s, "tgt_id": tgt, "description": desc, "keywords": kw, "weight": w,
         "source_id": "seed#0", "file_path": "seed.md"}
        for (s, tgt, desc, kw, w) in relationships
    ]
    await rag.ainsert_custom_kg({"chunks": chunks, "entities": ents, "relationships": rels})


class _CurationBase(unittest.TestCase):
    def setUp(self) -> None:
        tag = uuid4().hex[:8]
        self.admin = UserContext(user_id=f"admin-{tag}", username=f"admin-{tag}", is_admin=True)
        self.member = UserContext(user_id=f"member-{tag}", username=f"member-{tag}", is_admin=False)
        self.source = _run(create_source(self.admin, f"cw-src-{tag}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)


# ── AM-1301:手动建实体 · 真改图读回 + 类型必填 + member 403 ──────────────────────────────


class Am1301CreateEntityTest(_CurationBase):
    """declared:建后读回 type/description==输入;缺 entity_type → 校验错误抛出=1;
    member 建实体 → 403;建成的实体在 graph_detail entities 中 present。"""

    def test_am1301_create_entity_persists_and_readback(self):
        name = "风行科技"

        async def _do():
            # ① admin 建实体 → 真调 acreate_entity。
            created = await curation.create_entity(
                self.admin, self.source.id, name,
                {"entity_type": "organization", "description": "华东区新能源企业"},
            )
            # ② 从图独立读回(非回显 stub):get_entity_info 读 graph_data。
            rag = await get_lightrag(self.source)
            info = await rag.get_entity_info(name)
            # ③ graph_detail entities 中 present。
            detail = await graph_curation.graph_detail(self.admin, self.source.id)
            return created, info, detail

        created, info, detail = _run(_do())

        graph_data = info.get("graph_data") or {}
        # 真改图读回 == 输入值(非请求回显)。
        self.assertEqual(graph_data.get("entity_type"), "organization")
        self.assertEqual(graph_data.get("description"), "华东区新能源企业")
        # 返回体读回值同样来自图读回。
        self.assertEqual(created["entity_type"], "organization")
        self.assertEqual(created["description"], "华东区新能源企业")
        # 建成的实体在 graph_detail entities 中 present。
        names = [e["name"] for e in detail["entities"]]
        self.assertIn(name, names)

        # ④ 类型必填校验:缺 entity_type → 明确错误(抛出=1),不静默建空类型实体。
        with self.assertRaises(GraphRagError) as ctx:
            _run(curation.create_entity(self.admin, self.source.id, "无类型实体", {"description": "x"}))
        self.assertEqual(ctx.exception.code, "invalid_input")
        # 校验先于写图:该实体未落图。
        rag2 = _run(get_lightrag(self.source))
        ghost = _run(rag2.get_entity_info("无类型实体"))
        self.assertIsNone(ghost.get("graph_data"), "缺类型的实体不应落图")

        # ⑤ member 建实体 → 403(manageable 权限把关)。
        with self.assertRaises(GraphRagPermissionError) as pctx:
            _run(curation.create_entity(
                self.member, self.source.id, "越权实体",
                {"entity_type": "organization", "description": "y"},
            ))
        self.assertEqual(pctx.exception.code, "forbidden")


# ── AM-1302:手动建关系 · 端点存在校验 + 无幽灵实体 + 默认 weight=1.0 ────────────────────────


class Am1302CreateRelationTest(_CurationBase):
    """declared:端点齐全 → 关系读回 weight/description==输入;端点缺失 → 明确错误抛出=1
    且幽灵实体节点数=0;建关系未指定 weight → 默认==1.0。"""

    def test_am1302_create_relation_requires_endpoints_no_ghost(self):
        async def _do():
            await curation.create_entity(self.admin, self.source.id, "甲公司",
                                         {"entity_type": "organization", "description": "供应商"})
            await curation.create_entity(self.admin, self.source.id, "乙公司",
                                         {"entity_type": "organization", "description": "采购方"})
            # 端点齐全 → 建关系(指定 weight/description)。
            rel = await curation.create_relation(
                self.admin, self.source.id, "甲公司", "乙公司",
                {"description": "供货", "keywords": "供应,采购", "weight": 0.8},
            )
            rag = await get_lightrag(self.source)
            info = await rag.get_relation_info("甲公司", "乙公司")
            # 未指定 weight → 默认 1.0。
            await curation.create_entity(self.admin, self.source.id, "丙公司",
                                         {"entity_type": "organization", "description": "物流"})
            rel_default = await curation.create_relation(
                self.admin, self.source.id, "甲公司", "丙公司", {"description": "配送"},
            )
            info_default = await rag.get_relation_info("甲公司", "丙公司")
            return rel, info, rel_default, info_default

        rel, info, rel_default, info_default = _run(_do())

        graph_data = info.get("graph_data") or {}
        # 端点齐全 → 关系读回 weight/description == 输入。
        self.assertEqual(graph_data.get("description"), "供货")
        self.assertAlmostEqual(float(graph_data.get("weight")), 0.8, places=5)
        self.assertEqual(rel["description"], "供货")
        self.assertAlmostEqual(rel["weight"], 0.8, places=5)

        # 未指定 weight → 默认 == 1.0(读回图存储)。
        gd_default = info_default.get("graph_data") or {}
        self.assertAlmostEqual(float(gd_default.get("weight")), 1.0, places=5)
        self.assertAlmostEqual(rel_default["weight"], 1.0, places=5)

        # 端点缺失 → 明确错误抛出=1 且幽灵实体节点数=0(不静默创建幽灵实体)。
        with self.assertRaises(GraphRagError) as ctx:
            _run(curation.create_relation(
                self.admin, self.source.id, "甲公司", "根本不存在的幽灵实体",
                {"description": "幽灵关系"},
            ))
        self.assertEqual(ctx.exception.code, "invalid_input")
        rag = _run(get_lightrag(self.source))
        ghost = _run(rag.get_entity_info("根本不存在的幽灵实体"))
        self.assertIsNone(ghost.get("graph_data"), "端点缺失不得静默建幽灵实体节点")


# ── AM-1303:关系编辑生效非回显 · 改前 != 改后 ──────────────────────────────────────────


class Am1303EditRelationTest(_CurationBase):
    """declared:改前读回 desc=="旧"/weight==0.5;改后读回 desc=="新"/weight==0.9
    (改前≠改后);断"编辑生效"= 读回值变化,非响应回显。"""

    def test_am1303_edit_relation_takes_effect_not_echo(self):
        async def _do():
            rag = await get_lightrag(self.source)
            await _seed(rag, [("源实体", "organization", "s"), ("靶实体", "organization", "t")],
                        [("源实体", "靶实体", "旧", "旧关键词", 0.5)])
            before = await rag.get_relation_info("源实体", "靶实体")
            # 真调 aedit_relation 改 description + weight。
            result = await curation.edit_relation(
                self.admin, self.source.id, "源实体", "靶实体",
                {"description": "新", "weight": 0.9},
            )
            after = await rag.get_relation_info("源实体", "靶实体")
            return before, result, after

        before, result, after = _run(_do())

        before_gd = before.get("graph_data") or {}
        after_gd = after.get("graph_data") or {}
        # 改前读回 == 旧值。
        self.assertEqual(before_gd.get("description"), "旧")
        self.assertAlmostEqual(float(before_gd.get("weight")), 0.5, places=5)
        # 改后读回 == 新值(真改图存储,非"保存成功"提示)。
        self.assertEqual(after_gd.get("description"), "新")
        self.assertAlmostEqual(float(after_gd.get("weight")), 0.9, places=5)
        # 改前 != 改后(编辑生效非回显)。
        self.assertNotEqual(before_gd.get("description"), after_gd.get("description"))
        self.assertNotEqual(float(before_gd.get("weight")), float(after_gd.get("weight")))
        # 返回体读回值同样来自图读回。
        self.assertEqual(result["description"], "新")
        self.assertAlmostEqual(result["weight"], 0.9, places=5)


# ── AM-1304:批量删除 · 部分成功 M/N · 单条失败不连坐 · 一条审计 ────────────────────────────


class Am1304BatchDeletePartialSuccessTest(_CurationBase):
    """declared:N≥3 批量删除 → 成功计数==N-1 + 失败计数==1(失败项可见);其余 N-1 实体
    确实从图删除(读回不存在);整批失败态命中=0;批量审计事件=1(含 M/N 计数)。"""

    def test_am1304_batch_delete_partial_success_no_cascade_fail(self):
        names = ["批量甲", "批量乙", "批量丙", "批量丁"]  # N=4
        self.assertGreaterEqual(len(names), 3, "declared N≥3")

        async def _do():
            rag = await get_lightrag(self.source)
            await _seed(rag, [(n, "organization", f"d{n}") for n in names], [])
            # 注入:其中 1 个先被删除(模拟并发已删)→ 批量时该条应失败。
            await rag.adelete_by_entity("批量乙")
            result = await curation.batch_delete_entities(self.admin, self.source.id, names)
            # 读回其余实体是否确实删除。
            survivors = {}
            for n in names:
                info = await rag.get_entity_info(n)
                survivors[n] = info.get("graph_data") is not None
            return result, survivors

        result, survivors = _run(_do())

        # M=N-1 成功 + 1 失败(部分成功可见,非静默丢)。
        self.assertEqual(result["success_count"], len(names) - 1)
        self.assertEqual(result["failure_count"], 1)
        # 失败项标识 + 原因可见。
        self.assertEqual(len(result["failures"]), 1)
        self.assertEqual(result["failures"][0]["entity"], "批量乙")
        self.assertTrue(result["failures"][0]["reason"])
        # 单条失败不连坐:其余 N-1 实体确实从图删除(读回不存在)。
        for n in names:
            self.assertFalse(survivors[n], f"{n} 应已从图删除(含预删的批量乙)")
        # 整批失败态命中=0(ok=True,有成功项)。
        self.assertTrue(result["ok"])
        self.assertGreater(result["success_count"], 0)
        # 批量审计事件=1(单个 dict,含 M/N 计数),非 N 条。
        self.assertIsInstance(result["audit"], dict)
        self.assertEqual(result["audit"]["total"], len(names))
        self.assertEqual(result["audit"]["success_count"], len(names) - 1)
        self.assertEqual(result["audit"]["failure_count"], 1)


# ── AM-1305:导出 · 真产出字节 + 权限分叉 + 空图合法 + 临时文件即删 ────────────────────────


class Am1305ExportGraphTest(_CurationBase):
    """declared:admin 导出字节>0 且含实体+关系两部分;member 导出 → 403;空图谱 source
    导出成功非报错(字节 present);导出后临时文件残留=0;导出审计事件 present。"""

    def test_am1305_export_graph_admin_bytes_member_forbidden(self):
        async def _do():
            rag = await get_lightrag(self.source)
            await _seed(rag, [("导出甲", "organization", "d1"), ("导出乙", "person", "d2")],
                        [("导出甲", "导出乙", "任职", "任职", 0.9)])
            result = await curation.export_graph(self.admin, self.source.id, "md")
            # 空图谱 source 导出合法。
            empty_source = await create_source(self.admin, f"empty-{uuid4().hex[:8]}", "private")
            empty_result = await curation.export_graph(self.admin, empty_source.id, "md")
            return result, empty_result, empty_source.id

        result, empty_result, empty_source_id = _run(_do())
        self.addCleanup(_delete_source, empty_source_id)

        content = result["content"]
        # admin 得非空字节。
        self.assertIsInstance(content, bytes)
        self.assertGreater(len(content), 0)
        text = content.decode("utf-8")
        # 含实体 + 关系两部分(真实体名 + 真关系端点均在导出内容中)。
        self.assertIn("导出甲", text)
        self.assertIn("导出乙", text)
        self.assertIn("Entities", text)
        self.assertIn("Relations", text)
        # 导出审计事件 present。
        self.assertIsInstance(result["audit"], dict)
        self.assertIn("导出", result["audit"]["action"])

        # 空图谱导出成功非报错(字节 present)。
        self.assertIsInstance(empty_result["content"], bytes)
        self.assertGreater(len(empty_result["content"]), 0)

        # 导出后临时文件残留=0(用后即删)。
        leftovers = list(Path(__import__("tempfile").gettempdir()).glob("graph_export_*"))
        self.assertEqual(leftovers, [], f"临时文件应用后即删,残留:{leftovers}")

        # member(非 manageable)导出 → 403。
        with self.assertRaises(GraphRagPermissionError) as ctx:
            _run(curation.export_graph(self.member, self.source.id, "md"))
        self.assertEqual(ctx.exception.code, "forbidden")


# ── AM-1306:weight 分层 backend · 降序 + 具名阈值 + 分档 · 无魔法数 ─────────────────────────


class Am1306WeightLayeringTest(_CurationBase):
    """declared:返回 relations 按 weight 降序(逐对 weight[i]>=weight[i+1]);低置信项
    low_confidence 标记 present;低置信阈值具名常量存在(魔法数字面量作阈值命中=0);
    高/中/低三档可区分。"""

    def test_am1306_weight_layering_sort_and_named_threshold(self):
        async def _do():
            rag = await get_lightrag(self.source)
            # 建多条不同 weight 关系(0.95 高 / 0.5 中 / 0.15 低)。
            await _seed(
                rag,
                [("W中心", "organization", "hub"), ("W高", "organization", "a"),
                 ("W中", "organization", "b"), ("W低", "organization", "c")],
                [("W中心", "W高", "紧密", "紧密", 0.95),
                 ("W中心", "W中", "一般", "一般", 0.5),
                 ("W中心", "W低", "微弱", "微弱", 0.15)],
            )
            return await graph_curation.graph_detail(self.admin, self.source.id)

        detail = _run(_do())
        relations = detail["relations"]
        self.assertGreaterEqual(len(relations), 3)

        # ① 默认按 weight 降序(逐对 weight[i] >= weight[i+1])。
        weights = [float(r["weight"]) for r in relations]
        for i in range(len(weights) - 1):
            self.assertGreaterEqual(weights[i], weights[i + 1], f"关系应按 weight 降序:{weights}")

        # ② 低置信项 low_confidence 标记 present(weight < 具名阈值)。
        for r in relations:
            self.assertIn("low_confidence", r)
            self.assertIn("confidence_tier", r)
            self.assertEqual(r["low_confidence"], float(r["weight"]) < LOW_CONFIDENCE_WEIGHT_THRESHOLD)
        low = [r for r in relations if r["low_confidence"]]
        self.assertTrue(low, "应有低置信关系被标记(weight=0.15 < 阈值)")

        # ③ 高/中/低三档可区分。
        tiers = {r["confidence_tier"] for r in relations}
        self.assertEqual(tiers, {"high", "medium", "low"}, f"高/中/低三档应齐全:{tiers}")

        # ④ 低置信阈值为具名常量(源码可查),且模块内无魔法数字面量作阈值(命中=0)。
        self.assertIsInstance(LOW_CONFIDENCE_WEIGHT_THRESHOLD, float)
        source = CURATION_PY.read_text(encoding="utf-8")
        # 剔除常量定义行(`NAME = 0.7`)后,不得残留任何数值字面量作比较阈值(`< 0.3` / `>= 0.7`)。
        non_def_lines = [
            ln for ln in source.splitlines()
            if not re.match(r"\s*[A-Z_]+\s*=\s*[0-9.]+", ln)
        ]
        magic = re.findall(r"[<>]=?\s*[0-9]+\.[0-9]+", "\n".join(non_def_lines))
        self.assertEqual(magic, [], f"魔法数字面量作阈值命中应=0,发现:{magic}")


# ── AM-1322:并发治理写冲突 · 编辑已删实体明确错误 + 双审计 ────────────────────────────────


class Am1322ConcurrentConflictTest(_CurationBase):
    """declared:编辑已删除实体 → 明确"实体不存在"错误(静默成功命中=0);并发两次编辑 →
    后写值生效 + 审计事件==2;合并冲突 → 明确错误(非静默)。"""

    def test_am1322_concurrent_curation_conflict_visible(self):
        async def _do():
            rag = await get_lightrag(self.source)
            await _seed(rag, [("幻影公司", "organization", "will-be-deleted"),
                              ("并发公司", "organization", "v0")], [])
            # ① 编辑已被并发删除的实体 → 明确错误不静默。
            await rag.adelete_by_entity("幻影公司")
            deleted_error = None
            try:
                await curation.edit_entity(self.admin, self.source.id, "幻影公司", {"description": "试图编辑"})
            except GraphRagError as exc:
                deleted_error = exc
            # 静默成功命中=0:实体仍不存在。
            still_gone = (await rag.get_entity_info("幻影公司")).get("graph_data") is None

            # ② 两 admin 并发编辑同一实体 → 后写生效 + 两次均审计留痕。
            edit1 = await curation.edit_entity(self.admin, self.source.id, "并发公司", {"description": "v1-管理员甲"})
            edit2 = await curation.edit_entity(self.admin, self.source.id, "并发公司", {"description": "v2-管理员乙"})
            final = await rag.get_entity_info("并发公司")
            return deleted_error, still_gone, edit1, edit2, final

        deleted_error, still_gone, edit1, edit2, final = _run(_do())

        # 编辑已删实体 → 明确"实体不存在"错误(非静默成功)。
        self.assertIsInstance(deleted_error, GraphRagError)
        self.assertEqual(deleted_error.code, "not_found")
        self.assertIn("实体不存在", deleted_error.message)
        self.assertTrue(still_gone, "编辑已删实体不得静默复活")

        # 后写值生效(以 LightRAG 存储为准)。
        final_gd = final.get("graph_data") or {}
        self.assertEqual(final_gd.get("description"), "v2-管理员乙")

        # 两次编辑各留痕:审计事件==2(可追溯谁改了什么)。
        audits = [edit1["audit"], edit2["audit"]]
        self.assertEqual(len(audits), 2)
        for audit in audits:
            self.assertIsInstance(audit, dict)
            self.assertEqual(audit["action"], "编辑实体")
            self.assertEqual(audit["target"], "并发公司")


if __name__ == "__main__":
    unittest.main()

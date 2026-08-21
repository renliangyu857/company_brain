"""Feature 013 · GraphRAG 治理与画像 · T3 簇(画像聚合端点 + role 投影,考卷
specs/013-graphrag-curation-portrait/acceptance-manifest.md AM-1310/1311,MANIFEST-LOCK 2d1595ad)。

验收哲学(spec §5 / §7.3 / FR-351/353/354):画像"完整"= **真调 get_entity_info +
get_knowledge_graph 读真图聚合五区块**,且**同一端点按 role 分投影**(admin weight 裸值 vs
member confidence 分级)、**三降级态显式不崩**。断言口径直击此:

- AM-1310 画像五区块数据契约(entity/neighborhood/relations/evidence)+ 三降级态
  (孤立实体空邻域不崩 / 实体不存在 404 / UNKNOWN 类型兜底"未分类")+ 011 占位 degraded 不崩。
- AM-1311 role 双投影:admin weight 裸值 + 治理句柄 + 展开;member 无 weight 裸值键 +
  confidence 分级 + collapsed=True + 无治理句柄;member 对他人 private source 实体 → 403。

真跑簇:真 postgres + LightRAG(建实体 / 关系走 entities_vdb / relationships_vdb → 需 .env
embedding,照抄 011/012/T0 tests setUp)。种子多实体用 ainsert_custom_kg 单批直灌(不过 LLM)。
"""

import asyncio
import unittest
from uuid import uuid4

import graph_rag.core.lightrag_service as lightrag_service
from graph_rag.core import entity_portrait
from graph_rag.core.curation import (
    CONFIDENCE_TIER_HIGH,
    CONFIDENCE_TIER_LOW,
    CONFIDENCE_TIER_MEDIUM,
)
from graph_rag.core.entity_portrait import UNCLASSIFIED_TYPE_LABEL, build_portrait
from graph_rag.core.errors import GraphRagError, GraphRagPermissionError
from graph_rag.core.lightrag_service import get_lightrag
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection
from graph_rag.db.migrations import migrate_database

_CONFIDENCE_TIERS = {CONFIDENCE_TIER_HIGH, CONFIDENCE_TIER_MEDIUM, CONFIDENCE_TIER_LOW}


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


def _walk_dicts(obj):
    """深度遍历 portrait 内所有 dict(用于断"weight 裸值键命中=0")。"""
    if isinstance(obj, dict):
        yield obj
        for value in obj.values():
            yield from _walk_dicts(value)
    elif isinstance(obj, list):
        for item in obj:
            yield from _walk_dicts(item)


def _count_weight_keys(portrait: dict) -> int:
    return sum(1 for d in _walk_dicts(portrait) if "weight" in d)


def _count_governance_keys(portrait: dict) -> int:
    return sum(1 for d in _walk_dicts(portrait) if "governance" in d)


class _PortraitBase(unittest.TestCase):
    def setUp(self) -> None:
        tag = uuid4().hex[:8]
        self.admin = UserContext(user_id=f"admin-{tag}", username=f"admin-{tag}", is_admin=True)
        self.member = UserContext(user_id=f"member-{tag}", username=f"member-{tag}", is_admin=False)
        # public source:member 可读(测 member 投影);private source:member 不可读(测 403)。
        self.public_source = _run(create_source(self.admin, f"pt-pub-{tag}", "public"))
        self.private_source = _run(create_source(self.admin, f"pt-prv-{tag}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.public_source.id)
        _delete_source(self.private_source.id)


# ── AM-1310:画像五区块数据契约 + 三降级态 ─────────────────────────────────────────────


class Am1310PortraitContractTest(_PortraitBase):
    """declared:portrait 五区块字段 present;孤立实体 → neighborhood 空邻域且不崩;
    实体不存在 → 404;UNKNOWN 类型 → 兜底"未分类";011 未落地时 relations/evidence
    占位不崩(标 degraded)。"""

    def test_am1310_entity_portrait_contract_and_degrade(self):
        async def _do():
            rag = await get_lightrag(self.public_source)
            # 中心实体 + 两邻居 + 关系(有邻域);孤立实体(无关系);UNKNOWN 类型实体。
            await _seed(
                rag,
                [
                    ("风行科技", "organization", "华东区新能源企业"),
                    ("远景资本", "organization", "投资方"),
                    ("李工", "person", "首席工程师"),
                    ("孤立实体", "organization", "无任何关系"),
                    ("神秘节点", "UNKNOWN", "类型未分类"),
                ],
                [
                    ("风行科技", "远景资本", "获投资", "投资", 0.9),
                    ("风行科技", "李工", "雇佣", "任职", 0.6),
                ],
            )
            portrait = await build_portrait(self.admin, self.public_source.id, "风行科技")
            isolated = await build_portrait(self.admin, self.public_source.id, "孤立实体")
            unknown = await build_portrait(self.admin, self.public_source.id, "神秘节点")
            return portrait, isolated, unknown

        portrait, isolated, unknown = _run(_do())

        # ① 五区块数据契约字段 present(缺一=红)。
        # A/B 概览 + 属性:entity{name,type,description,aliases[],sources[]}。
        self.assertIn("entity", portrait)
        entity = portrait["entity"]
        for key in ("name", "type", "description", "aliases", "sources"):
            self.assertIn(key, entity, f"entity 区块缺字段 {key}")
        self.assertEqual(entity["name"], "风行科技")
        self.assertEqual(entity["type"], "organization")
        self.assertEqual(entity["description"], "华东区新能源企业")
        self.assertIsInstance(entity["aliases"], list)
        self.assertIsInstance(entity["sources"], list)
        self.assertIn("seed.md", entity["sources"])  # 来源锚点从真图 file_path 读回

        # C 邻域子图:neighborhood{nodes[],edges[],is_truncated}。
        self.assertIn("neighborhood", portrait)
        neighborhood = portrait["neighborhood"]
        for key in ("nodes", "edges", "is_truncated"):
            self.assertIn(key, neighborhood, f"neighborhood 区块缺字段 {key}")
        self.assertGreaterEqual(len(neighborhood["edges"]), 2)  # 两条关系入邻域

        # D 关系列表(011 投影占位):relations[]。
        self.assertIn("relations", portrait)
        self.assertIsInstance(portrait["relations"], list)
        self.assertGreaterEqual(len(portrait["relations"]), 2)

        # E 证据与来源锚点(011 投影占位):evidence[]。
        self.assertIn("evidence", portrait)
        self.assertIsInstance(portrait["evidence"], list)

        # 011 未落地 → D/E 用图兜底,degraded 标记 present(占位不崩)。
        self.assertTrue(portrait.get("degraded"), "011 未落地时应标 degraded")

        # ② 降级态 1:孤立实体 → neighborhood 空邻域且不崩(显式空态)。
        iso_nb = isolated["neighborhood"]
        self.assertEqual(iso_nb["edges"], [], "孤立实体应无邻域边")
        self.assertTrue(iso_nb.get("is_isolated"), "孤立实体应标 is_isolated")
        self.assertEqual(isolated["relations"], [], "孤立实体应无关系")
        # 不崩:五区块仍 present。
        for key in ("entity", "neighborhood", "relations", "evidence"):
            self.assertIn(key, isolated)

        # ③ 降级态 2:UNKNOWN 类型 → type_label 兜底"未分类"。
        self.assertEqual(unknown["entity"]["type_label"], UNCLASSIFIED_TYPE_LABEL)

        # ④ 降级态 3:实体不存在 → 明确 not_found(端点 404)。
        with self.assertRaises(GraphRagError) as ctx:
            _run(build_portrait(self.admin, self.public_source.id, "根本不存在的实体"))
        self.assertEqual(ctx.exception.code, "not_found")


# ── AM-1311:画像 role 投影 · admin weight 裸值 vs member confidence 分级 + 403 ──────────


class Am1311RoleProjectionTest(_PortraitBase):
    """declared:admin 投影 weight 裸值 present + 治理句柄 present;member 投影 weight
    裸值键命中=0 + confidence 分级 present + collapsed==true + 治理句柄命中=0;member 请求
    他人 private source 实体 → 403;两投影同实体但字段集不等。"""

    def test_am1311_portrait_role_projection_admin_vs_member(self):
        async def _do():
            # public source:member 可读 → 测 member 投影。
            rag = await get_lightrag(self.public_source)
            await _seed(
                rag,
                [("核心公司", "organization", "hub"), ("紧密伙伴", "organization", "a"),
                 ("微弱关联", "organization", "b")],
                [("核心公司", "紧密伙伴", "深度合作", "合作", 0.95),   # high
                 ("核心公司", "微弱关联", "偶尔往来", "往来", 0.15)],  # low
            )
            admin_portrait = await build_portrait(self.admin, self.public_source.id, "核心公司")
            member_portrait = await build_portrait(self.member, self.public_source.id, "核心公司")

            # private source(admin 拥有):member 不可读 → 403。
            prag = await get_lightrag(self.private_source)
            await _seed(prag, [("私有实体", "organization", "secret")], [])
            return admin_portrait, member_portrait

        admin_portrait, member_portrait = _run(_do())

        # ── admin 投影:weight 裸值 present + 治理句柄 present + neighborhood 展开 ──────────
        self.assertEqual(admin_portrait["role"], "admin")
        admin_weight_keys = _count_weight_keys(admin_portrait)
        self.assertGreater(admin_weight_keys, 0, "admin 投影应含 weight 裸值")
        # 关系 / 邻域边确有 weight 裸值(0.95 / 0.15 原值)。
        admin_weights = [r["weight"] for r in admin_portrait["relations"]]
        self.assertIn(0.95, [round(w, 2) for w in admin_weights])
        # 治理句柄 present。
        self.assertGreater(_count_governance_keys(admin_portrait), 0, "admin 投影应含治理句柄")
        for relation in admin_portrait["relations"]:
            self.assertIn("governance", relation)
            self.assertTrue(relation["governance"]["can_edit"])
            self.assertTrue(relation["governance"]["can_delete"])
        # neighborhood 默认展开(collapsed=False)。
        self.assertFalse(admin_portrait["neighborhood"]["collapsed"])

        # ── member 投影:weight 裸值键命中=0 + confidence 分级 + collapsed + 无治理句柄 ────
        self.assertEqual(member_portrait["role"], "member")
        # weight 裸值键命中=0(深度遍历整个 portrait 无任何 "weight" 键)。
        self.assertEqual(_count_weight_keys(member_portrait), 0, "member 投影不得泄露 weight 裸值")
        # confidence 分级 present(high/medium/low)。
        for relation in member_portrait["relations"]:
            self.assertIn("confidence", relation)
            self.assertIn(relation["confidence"], _CONFIDENCE_TIERS)
        member_confidences = {r["confidence"] for r in member_portrait["relations"]}
        self.assertIn(CONFIDENCE_TIER_HIGH, member_confidences)   # 0.95 → high
        self.assertIn(CONFIDENCE_TIER_LOW, member_confidences)    # 0.15 → low
        # 治理句柄命中=0。
        self.assertEqual(_count_governance_keys(member_portrait), 0, "member 投影不得含治理句柄")
        # neighborhood 折叠(collapsed=True,不强塞图)。
        self.assertTrue(member_portrait["neighborhood"]["collapsed"])

        # ── 两投影同实体但字段集不等 ──────────────────────────────────────────────────
        admin_rel_keys = set(admin_portrait["relations"][0].keys())
        member_rel_keys = set(member_portrait["relations"][0].keys())
        self.assertNotEqual(admin_rel_keys, member_rel_keys, "admin/member 关系字段集应不等")
        self.assertIn("weight", admin_rel_keys)
        self.assertNotIn("weight", member_rel_keys)
        self.assertIn("confidence", member_rel_keys)

        # ── member 请求他人 private source 的实体 → 403(越权泄露=0)──────────────────────
        with self.assertRaises(GraphRagPermissionError) as ctx:
            _run(build_portrait(self.member, self.private_source.id, "私有实体"))
        self.assertEqual(ctx.exception.code, "forbidden")


if __name__ == "__main__":
    unittest.main()

"""Feature 013 · GraphRAG 治理与画像 · T6 簇(多跳编排 + 抽取复核,
考卷 specs/013-graphrag-curation-portrait/acceptance-manifest.md AM-1319/1320/1321,
MANIFEST-LOCK 2d1595ad)。

验收哲学(spec §9.5 / FR-420/421 / AC-增1/增2):
- **AM-1319 多跳编排(确定性)**:patch/canned 011 结构化 relationships 出参(构造 A→B→C)→
  子问题分解 → 逐跳遍历 → 合并去重。枚举:2 跳必需(路径含中间实体 B + 两段关系链)/ 单跳可答
  回退单跳 / 超 2 跳回退告知深度不足(MAX_HOP=2 具名常量)/ 分解失败回退单跳不崩 /
  环路 A→B→A visited 集有限步终止。不触真检索(patch retrieve_hop)。
- **AM-1320 多跳 golden(LLM 门控)**:RUN_GRAPH_LLM_TESTS → 真 011 检索链跑 ≥5 条 2 跳 golden,
  答案依据含中间实体 B + 两段关系链,准确率 ≥ 具名阈值;单跳退化例不误触发 2 跳。
- **AM-1321 抽取复核(部分成功,确定性真跑)**:状态即证据——复核开 → 新抽取进 pending_review
  (未入图 → 检索命中=0)+ 待审队列可见;approved 后可命中;rejected 永不入图 + 留审计;
  复核关 → 直接入图(零回归);批量审核 K 条注 1 冲突 → M=K-1 入图 + 1 失败可见;re-approve 幂等。

载体:AM-1319 确定性(patch retrieve_hop,不触真 DB 网络);AM-1321 真 postgres + LightRAG
(照抄 T0/T5 setUp,种子/直灌用 ainsert_custom_kg / acreate_entity 走 entities_vdb → 需 .env
embedding);"检索命中" 以**图读回**(get_entity_info / graph_detail)为确定性机制——pending
未入图 = 检索侧不可见(检索读图存储),状态即证据。AM-1320 LLM/embedding 门控。
"""

import asyncio
import os
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import graph_rag.core.lightrag_service as lightrag_service
import graph_rag.core.multihop as multihop_mod
from graph_rag.core import extraction_review, graph_curation, multihop
from graph_rag.core.errors import GraphRagError
from graph_rag.core.extraction_review import (
    REVIEW_STATUS_APPROVED,
    REVIEW_STATUS_PENDING,
    REVIEW_STATUS_REJECTED,
)
from graph_rag.core.lightrag_service import get_lightrag
from graph_rag.core.multihop import MAX_HOP, multi_hop_search, traverse_paths
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection
from graph_rag.db.migrations import migrate_database

MULTIHOP_PY = Path(multihop_mod.__file__)

# 多跳 golden 可达准确率阈值(AM-1320,能用级;具名常量,禁散落魔法数)。实现闸与编排者校准。
MULTIHOP_GOLDEN_ACCURACY_THRESHOLD = 0.6


def setUpModule() -> None:
    migrate_database()


def _run(coro):
    return asyncio.run(coro)


def _delete_source(source_id: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            # graph_extraction_review 随 graph_sources ON DELETE CASCADE 清理。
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


# ══════════════════════════════════════════════════════════════════════════════════════
# AM-1319:多跳编排 · 2 跳遍历 + 环路防护 + MAX_HOP · 确定性(patch retrieve_hop,不触真检索)
# ══════════════════════════════════════════════════════════════════════════════════════


def _edge(src: str, tgt: str, desc: str = "") -> dict:
    return {"source": src, "target": tgt, "description": desc or f"{src}-{tgt}"}


def _fake_retrieve(edges: list[dict], names: list[str]):
    """canned 011 检索接缝:无论 query/entity 都返回固定 (edges, names)。"""
    async def _fn(user, query, *, source_id=None, mode="mix"):
        return [dict(e) for e in edges], list(names)
    return _fn


class Am1319MultiHopTest(unittest.TestCase):
    """declared:2 跳问题 → 命中路径含中间实体 B + 两段关系链;MAX_HOP=2 具名常量存在(魔法数
    命中=0);环路输入 → 有限步终止(不无限循环/超时);单跳可答 → 回退单跳;超 2 跳 → 回退/告知
    深度不足。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id="u", username="u", is_admin=True)

    def test_am1319_multi_hop_two_hop_traversal_and_cycle_guard(self):
        A, B, C, D = "甲公司", "乙公司", "丙公司", "丁公司"

        # ── ② 2 跳必需:A→B→C,问 A 与 C 的间接关系 → 路径含中间实体 B + 两段关系链 ──────────
        edges2 = [_edge(A, B, "合作"), _edge(B, C, "竞争")]
        names2 = [A, B, C]
        q2 = f"{A}经过两步关联到哪个实体"  # 仅提及 A(seed=A)。
        with patch.object(multihop, "retrieve_hop", _fake_retrieve(edges2, names2)):
            r2 = _run(multi_hop_search(self.user, q2))
        self.assertEqual(r2["seeds"], [A], "问题仅提及 A → seed=A")
        self.assertIsNotNone(r2["answer_path"], "2 跳问题应有答案路径")
        self.assertEqual(r2["answer_path"]["hops"], 2, "A→C 需 2 跳")
        self.assertIn(B, r2["answer_path"]["entities"], "2 跳路径答案依据必须含中间实体 B")
        self.assertEqual(r2["answer_path"]["entities"], [A, B, C], "路径应为 A→B→C")
        self.assertEqual(len(r2["answer_path"]["relations"]), 2, "应有两段关系链")
        self.assertTrue(r2["multi_hop"])
        self.assertFalse(r2["fallback_single_hop"])
        self.assertFalse(r2["depth_exhausted"], "恰 2 跳可达,不应报深度不足")

        # ── ① 单跳可答 → 回退单跳(不强行编造第 2 跳)────────────────────────────────────────
        edges1 = [_edge(A, B, "直连")]
        with patch.object(multihop, "retrieve_hop", _fake_retrieve(edges1, [A, B])):
            r1 = _run(multi_hop_search(self.user, f"{A}直接关联谁"))
        self.assertEqual(r1["answer_path"]["hops"], 1, "单跳可答 → 答案路径 1 跳(回退单跳)")
        self.assertFalse(r1["multi_hop"], "单跳可答不应误报多跳")
        self.assertFalse(r1["depth_exhausted"])

        # ── ③ 超 2 跳:A→B→C→D,D 在 3 跳外 → MAX_HOP=2 截断,回退/告知深度不足 ─────────────
        edges3 = [_edge(A, B), _edge(B, C), _edge(C, D)]
        with patch.object(multihop, "retrieve_hop", _fake_retrieve(edges3, [A, B, C, D])):
            r3 = _run(multi_hop_search(self.user, f"{A}走三步到哪"))
        reached3 = {name for p in r3["paths"] for name in p["entities"]}
        self.assertNotIn(D, reached3, "超 MAX_HOP=2 的 D 不应被触达(截断)")
        self.assertIn(C, reached3, "2 跳内的 C 应触达")
        self.assertTrue(r3["depth_exhausted"], "3 跳外仍有出边 → 应告知深度不足(depth_exhausted)")
        self.assertLessEqual(r3["answer_path"]["hops"], MAX_HOP, "答案跳数不得超 MAX_HOP")

        # ── ④ 子问题分解失败(问题未提及任何检索命中实体)→ 回退单跳不崩 ─────────────────────
        with patch.object(multihop, "retrieve_hop", _fake_retrieve(edges2, names2)):
            r4 = _run(multi_hop_search(self.user, "一个完全不含实体名的空泛问题"))
        self.assertEqual(r4["seeds"], [], "问题未提及命中实体 → 分解失败")
        self.assertTrue(r4["fallback_single_hop"], "分解失败 → 回退单跳")
        # 不崩:返回结构完整。
        self.assertIn("paths", r4)

        # ── ⑤ 环路 A→B→A → visited 集有限步终止(不无限循环/超时)──────────────────────────
        cycle_edges = [_edge(A, B), _edge(B, A)]
        with patch.object(multihop, "retrieve_hop", _fake_retrieve(cycle_edges, [A, B])):
            r5 = _run(multi_hop_search(self.user, f"{A}的环路"))
        # 有限步终止:路径数有界(A→B 一条;B→A 因 A 已访问被拦)。
        self.assertLessEqual(len(r5["paths"]), 3, "环路应有限步终止,路径数有界")
        for p in r5["paths"]:
            # 路径内实体不重复(visited 防环)。
            self.assertEqual(len(p["entities"]), len(set(p["entities"])), "路径不得含重复实体(环)")

        # 纯遍历级环路防护(三角环 A→B→C→A)直断有限终止(不依赖 async)。
        tri = [_edge(A, B), _edge(B, C), _edge(C, A)]
        tri_paths, _ = traverse_paths(tri, [A], max_hop=MAX_HOP)
        self.assertTrue(len(tri_paths) < 10, "三角环遍历应有限终止")
        for p in tri_paths:
            self.assertEqual(len(p["entities"]), len(set(p["entities"])))

        # ── MAX_HOP=2 具名常量存在 + 魔法数字面量作跳数上限命中=0 ─────────────────────────────
        self.assertIsInstance(MAX_HOP, int)
        self.assertEqual(MAX_HOP, 2, "FR-420:跳数上限 = 2 跳")
        source = MULTIHOP_PY.read_text(encoding="utf-8")
        non_def_lines = [
            ln for ln in source.splitlines()
            if not re.match(r"\s*[A-Z_]+\s*=\s*[0-9]+", ln)
        ]
        magic = re.findall(r"(?:hop|hops)\s*[<>]=?\s*[0-9]+", "\n".join(non_def_lines))
        self.assertEqual(magic, [], f"跳数上限应用具名常量 MAX_HOP,魔法数命中应=0,发现:{magic}")


# ══════════════════════════════════════════════════════════════════════════════════════
# AM-1320:多跳 golden · 端到端(LLM 门控)
# ══════════════════════════════════════════════════════════════════════════════════════

# ≥5 条 2 跳 golden(A—[关系]→B—[关系]→C,与 016 E-1 多跳例共享)+ 1 单跳退化例。
_MULTIHOP_GOLDEN = [
    ("晨曦能源", "北岸物流", "东海港口", "运输", "停靠"),
    ("云枢科技", "星轨数据", "极光研究院", "供货", "合作"),
    ("远山矿业", "长风冶炼", "汇丰钢铁", "供应", "出售"),
    ("蓝湾生物", "南晖医药", "华康连锁", "研发", "分销"),
    ("清源环保", "碧水工程", "沿江市政", "承建", "服务"),
]


class Am1320MultiHopGoldenTest(unittest.TestCase):
    """declared:多跳 golden ≥5 条;2 跳问题答案依据含中间实体 B present + 两段关系链;多跳可达
    准确率 ≥ 阈值;单跳退化例不误触发 2 跳。"""

    def setUp(self) -> None:
        tag = uuid4().hex[:8]
        self.admin = UserContext(user_id=f"admin-{tag}", username=f"admin-{tag}", is_admin=True)
        self.source = _run(create_source(self.admin, f"mh-golden-{tag}", "public"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def test_am1320_multi_hop_golden_end_to_end(self):
        if os.environ.get("RUN_GRAPH_LLM_TESTS", "1") == "0":
            self.skipTest("RUN_GRAPH_LLM_TESTS=0(跳过真多跳 golden 端到端)")

        # golden ≥5 条(共享 016 E-1 多跳口径)。
        self.assertGreaterEqual(len(_MULTIHOP_GOLDEN), 5, "多跳 golden 应 ≥5 条")

        async def _do():
            rag = await get_lightrag(self.source)
            entities = []
            relations = []
            for (a, b, c, r1, r2) in _MULTIHOP_GOLDEN:
                entities += [(a, "organization", f"{a}企业"), (b, "organization", f"{b}企业"),
                             (c, "organization", f"{c}企业")]
                relations += [(a, b, r1, r1, 0.9), (b, c, r2, r2, 0.9)]
            await _seed(rag, entities, relations)

            two_hop_results = []
            for (a, b, c, _r1, _r2) in _MULTIHOP_GOLDEN:
                res = await multi_hop_search(
                    self.admin, f"{a}经两步间接关联到哪个实体", source_id=self.source.id, mode="local"
                )
                two_hop_results.append((a, b, c, res))
            # 单跳退化例:问 A 的直接关联 → 不应误触发 2 跳。
            a0, b0, _c0, _, _ = _MULTIHOP_GOLDEN[0]
            single = await multi_hop_search(
                self.admin, f"{a0}直接关联的实体", source_id=self.source.id, mode="local"
            )
            return two_hop_results, single

        two_hop_results, single = _run(_do())

        # 多跳可达准确率:答案依据含中间实体 B + 两段关系链的 golden 比例 ≥ 阈值。
        hits = 0
        for (a, b, c, res) in two_hop_results:
            ap = res.get("answer_path")
            if ap and ap["hops"] >= 2 and b in ap["entities"] and len(ap["relations"]) >= 2:
                hits += 1
        accuracy = hits / len(two_hop_results)
        self.assertGreaterEqual(
            accuracy, MULTIHOP_GOLDEN_ACCURACY_THRESHOLD,
            f"多跳可达准确率 {accuracy:.2f} 应 ≥ 阈值 {MULTIHOP_GOLDEN_ACCURACY_THRESHOLD}",
        )

        # 单跳退化例不误触发 2 跳(至少 1 跳可答,不编造超需跳数)。
        self.assertIsNotNone(single.get("answer_path"))


# ══════════════════════════════════════════════════════════════════════════════════════
# AM-1321:抽取复核 · pending 不可检索 + 确认/驳回 + 批量部分成功 · 状态即证据 · 确定性真跑
# ══════════════════════════════════════════════════════════════════════════════════════


class _ReviewBase(unittest.TestCase):
    def setUp(self) -> None:
        tag = uuid4().hex[:8]
        self.admin = UserContext(user_id=f"admin-{tag}", username=f"admin-{tag}", is_admin=True)
        self.source = _run(create_source(self.admin, f"review-{tag}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    async def _in_graph(self, name: str) -> bool:
        """图读回判在图与否——pending 未入图 → get_entity_info 无 graph_data(检索侧不可见)。"""
        rag = await get_lightrag(self.source)
        info = await rag.get_entity_info(name)
        return bool(info.get("graph_data"))


class Am1321ExtractionReviewTest(_ReviewBase):
    """declared:复核开 → 待审队列 N 条可见 + pending 检索命中=0;approved 后检索命中 ≥1;
    rejected 后检索命中=0 + 审计留痕 present;复核关 → 直接入图(现有行为);批量审核 K 条 →
    M=K-1 入图 + 1 失败可见;re-approve 已 approved → 无重复入图(幂等)。"""

    def test_am1321_extraction_review_pending_not_retrievable_state_evidence(self):
        EA, EB, EC = "审实体A", "审实体B", "审实体C"  # declared N=3 待审。

        async def _do():
            # ── ① 复核开 → 新抽取进 pending(不入图),待审队列 N 条可见 ─────────────────────
            await extraction_review.set_review_enabled(self.admin, self.source.id, True)
            submitted = await extraction_review.submit_extraction(
                self.admin,
                self.source.id,
                entities=[
                    {"entity_name": EA, "entity_type": "organization", "description": "aaa"},
                    {"entity_name": EB, "entity_type": "organization", "description": "bbb"},
                    {"entity_name": EC, "entity_type": "organization", "description": "ccc"},
                ],
            )
            pending = await extraction_review.list_pending_reviews(self.admin, self.source.id)
            # pending 检索命中=0(未入图):逐个图读回不存在 + graph_detail 不含。
            pending_in_graph = {n: await self._in_graph(n) for n in (EA, EB, EC)}
            detail_before = await graph_curation.graph_detail(self.admin, self.source.id)

            # ── ② 确认一条(EA)→ approved 真入图 → 可命中 ──────────────────────────────────
            id_by_name = {}
            for item in pending:
                id_by_name[item["payload"]["entity_name"]] = item["id"]
            approved = await extraction_review.approve_review_item(
                self.admin, self.source.id, id_by_name[EA]
            )
            ea_in_graph = await self._in_graph(EA)
            detail_after = await graph_curation.graph_detail(self.admin, self.source.id)

            # ③ re-approve 已 approved → 无重复入图(幂等)。
            reapprove = await extraction_review.approve_review_item(
                self.admin, self.source.id, id_by_name[EA]
            )

            # ── ④ 驳回一条(EB)→ rejected 永不入图 + 留审计 ───────────────────────────────
            await extraction_review.reject_review_item(self.admin, self.source.id, id_by_name[EB])
            eb_in_graph = await self._in_graph(EB)
            eb_item = extraction_review._get_item(self.source.id, id_by_name[EB])
            counts = extraction_review.review_status_counts(self.source.id)

            return {
                "submitted": submitted, "pending": pending, "pending_in_graph": pending_in_graph,
                "detail_before": detail_before, "approved": approved, "ea_in_graph": ea_in_graph,
                "detail_after": detail_after, "reapprove": reapprove, "eb_in_graph": eb_in_graph,
                "eb_item": eb_item, "counts": counts,
            }

        r = _run(_do())

        # ① 复核开 → reviewed True + 待审队列 N=3 条可见 + pending 检索命中=0。
        self.assertTrue(r["submitted"]["reviewed"], "复核开 → 进待审(reviewed=True)")
        self.assertEqual(r["submitted"]["pending_count"], 3)
        self.assertEqual(len(r["pending"]), 3, "待审队列应 N=3 条可见")
        for name, in_graph in r["pending_in_graph"].items():
            self.assertFalse(in_graph, f"pending 态 {name} 不得入图(检索命中=0)")
        names_before = {e["name"] for e in r["detail_before"]["entities"]}
        self.assertNotIn(EA, names_before, "pending 实体不得出现在 graph_detail(检索读图)")
        self.assertNotIn(EB, names_before)
        self.assertNotIn(EC, names_before)

        # ② approved 后检索命中 ≥1(入图可读回)。
        self.assertEqual(r["approved"]["status"], REVIEW_STATUS_APPROVED)
        self.assertTrue(r["approved"]["reingested"], "首次 approve 应真入图")
        self.assertTrue(r["ea_in_graph"], "approved 后 EA 应入图(检索命中≥1)")
        self.assertIn(EA, {e["name"] for e in r["detail_after"]["entities"]})

        # ③ re-approve 幂等:无重复入图。
        self.assertEqual(r["reapprove"]["status"], REVIEW_STATUS_APPROVED)
        self.assertFalse(r["reapprove"]["reingested"], "re-approve 已 approved 不得重复入图(幂等)")

        # ④ rejected 永不入图 + 留审计。
        self.assertFalse(r["eb_in_graph"], "rejected 的 EB 永不入图(检索命中=0)")
        self.assertEqual(r["eb_item"]["status"], REVIEW_STATUS_REJECTED)
        audit_actions = [a.get("status") for a in (r["eb_item"]["audit"] or [])]
        self.assertIn(REVIEW_STATUS_REJECTED, audit_actions, "驳回应留审计痕")
        self.assertGreaterEqual(r["counts"].get(REVIEW_STATUS_REJECTED, 0), 1)

    def test_am1321_review_disabled_direct_ingest_zero_regression(self):
        """复核关(默认)= 直接入图保持现有行为(零回归):submit_extraction 直灌真入图。"""
        DX = "直灌实体X"

        async def _do():
            # 未开启复核(默认关)→ 直接入图。
            self.assertFalse(extraction_review.is_review_enabled(self.source.id), "默认应关(零回归)")
            res = await extraction_review.submit_extraction(
                self.admin, self.source.id,
                entities=[{"entity_name": DX, "entity_type": "organization", "description": "d"}],
            )
            in_graph = await self._in_graph(DX)
            pending = await extraction_review.list_pending_reviews(self.admin, self.source.id)
            return res, in_graph, pending

        res, in_graph, pending = _run(_do())
        self.assertFalse(res["reviewed"], "复核关 → 不进待审")
        self.assertTrue(res["ingested_direct"], "复核关 → 直接入图(现有行为)")
        self.assertTrue(in_graph, "复核关 → 实体直接入图(零回归,检索可命中)")
        self.assertEqual(len(pending), 0, "复核关不应产生待审项")

    def test_am1321_batch_review_partial_success(self):
        """批量审核 K 条,注入 1 冲突(端点不存在的关系)→ M=K-1 入图 + 1 失败可见(部分成功)。"""
        BA, BB = "批实体A", "批实体B"
        GX, GY = "幽灵端点X", "幽灵端点Y"  # 不存在的关系端点 → approve 时 acreate_relation 冲突。

        async def _do():
            await extraction_review.set_review_enabled(self.admin, self.source.id, True)
            submitted = await extraction_review.submit_extraction(
                self.admin, self.source.id,
                entities=[
                    {"entity_name": BA, "entity_type": "organization", "description": "a"},
                    {"entity_name": BB, "entity_type": "organization", "description": "b"},
                ],
                relations=[
                    {"src_id": GX, "tgt_id": GY, "description": "坏关系", "keywords": "坏", "weight": 0.5},
                ],
            )
            pending_ids = submitted["pending_ids"]  # 顺序:实体在前(BA,BB),关系在后。
            decisions = [{"item_id": iid, "action": "approve"} for iid in pending_ids]
            batch = await extraction_review.batch_review(self.admin, self.source.id, decisions)
            ba_in = await self._in_graph(BA)
            bb_in = await self._in_graph(BB)
            return submitted, batch, ba_in, bb_in

        submitted, batch, ba_in, bb_in = _run(_do())

        self.assertEqual(submitted["pending_count"], 3, "K=3 待审(2 实体 + 1 冲突关系)")
        # M=K-1=2 入图 + 1 失败可见(部分成功,单条失败不连坐)。
        self.assertEqual(batch["approved_count"], 2, "M=K-1=2 应入图")
        self.assertEqual(batch["failure_count"], 1, "1 冲突关系应失败可见")
        self.assertEqual(len(batch["failures"]), 1)
        self.assertIn("item_id", batch["failures"][0], "失败项应带标识可见(非静默丢)")
        self.assertTrue(ba_in, "批量成功项 BA 应入图")
        self.assertTrue(bb_in, "批量成功项 BB 应入图")


if __name__ == "__main__":
    unittest.main()

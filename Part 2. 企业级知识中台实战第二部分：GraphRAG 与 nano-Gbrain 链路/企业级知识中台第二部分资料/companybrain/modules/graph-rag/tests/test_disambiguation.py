"""Feature 013 · GraphRAG 治理与画像 · T2 簇(半自动实体消歧)。

考卷 specs/013-graphrag-curation-portrait/acceptance-manifest.md
AM-1308 / AM-1309 / AM-1315(MANIFEST-LOCK 2d1595ad9108fdbe)。

验收哲学(spec §9 / AC-3):**人闸不可绕过**——系统只生成候选与证据,合不合由人说了算。
- AM-1308 消歧归一化候选:队列形态(members≥2 + status=pending + evidence.normalized_match)
  + 传递闭包成组 + τ_sim/k 具名常量(魔法数字面量作阈值=0)。【确定性,真 postgres,不跑 LLM】
- AM-1309 人闸不可绕过:候选生成期 amerge 调用=0(spy)+ confirm→单节点 + dismiss 持久化
  (重算不复现)+ 幂等(重复 confirm/dismiss 无累积)+ 批量逐组显式(K 组=K 次 merge)。【确定性】
- AM-1315 embedding 近邻能用级:真 embedding 找语义近邻候选(sim≥τ_sim + evidence.sim_score)
  + 类型不兼容不误入 + 两路合并去重。【RUN_GRAPH_LLM_TESTS 门控,真 embedding,~60s】

真跑簇:真 postgres:5432 + LightRAG(建实体走 entities_vdb → 需 .env embedding,照抄 T0
setUp);种子多实体用 ainsert_custom_kg 单批直灌(不过 LLM)。
"""

import asyncio
import os
import re
import unittest
from pathlib import Path
from uuid import uuid4

import graph_rag.core.disambiguation as disambig_mod
import graph_rag.core.lightrag_service as lightrag_service
from graph_rag.core import disambiguation
from graph_rag.core.disambiguation import (
    DISAMBIG_LEVENSHTEIN_MAX,
    DISAMBIG_SIM_THRESHOLD,
    DISAMBIG_TOPK,
)
from graph_rag.core.lightrag_service import get_lightrag
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection
from graph_rag.db.migrations import migrate_database

DISAMBIG_PY = Path(disambig_mod.__file__)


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


async def _seed(rag, entities: list[tuple], relationships: list[tuple] | None = None) -> None:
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
        for (s, tgt, desc, kw, w) in (relationships or [])
    ]
    await rag.ainsert_custom_kg({"chunks": chunks, "entities": ents, "relationships": rels})


class _DisambigBase(unittest.TestCase):
    def setUp(self) -> None:
        tag = uuid4().hex[:8]
        self.admin = UserContext(user_id=f"admin-{tag}", username=f"admin-{tag}", is_admin=True)
        self.member = UserContext(user_id=f"member-{tag}", username=f"member-{tag}", is_admin=False)
        self.source = _run(create_source(self.admin, f"dis-src-{tag}", "private"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def _sig(self, names):
        return {frozenset(m["name"] for m in g["members"]) for g in names}


# ── AM-1308:消歧归一化候选 · 队列形态 + 传递闭包 + 具名常量 · 确定性真跑 ────────────────────


class Am1308NormalizationCandidatesTest(_DisambigBase):
    """declared:归一化命中候选组 present(≥1);候选组 members≥2 + status=="pending" +
    evidence.normalized_match present;τ_sim/k 具名常量存在(源码可查,魔法数命中=0);
    传递闭包成组(A≈B、B≈C → 一组)。"""

    def test_am1308_disambiguation_normalization_candidates_named_consts(self):
        async def _do():
            rag = await get_lightrag(self.source)
            await _seed(
                rag,
                [
                    # 精确归一化组(内部空格 → 同 norm)。
                    ("云图数据", "organization", "a"),
                    ("云图 数据", "organization", "b"),
                    # 传递闭包组:norms acmecorp / acmecorp1 / acmecorp12
                    # A≈B(lev1)、B≈C(lev1),A≈C(lev2>k)→ 靠闭包并一组。
                    ("Acme Corp", "organization", "c"),
                    ("Acme Corp1", "organization", "d"),
                    ("Acme Corp12", "organization", "e"),
                    # 干扰项:不与任何组匹配。
                    ("完全无关的公司", "organization", "f"),
                ],
            )
            return await disambiguation.disambiguation_candidates(self.admin, self.source.id)

        groups = _run(_do())

        # ① 归一化命中候选组 present(≥1)。
        self.assertGreaterEqual(len(groups), 1, "归一化应至少命中一个候选组")

        # ② 每个候选组:members≥2 + status=="pending" + evidence.normalized_match present。
        for g in groups:
            self.assertGreaterEqual(len(g["members"]), 2, "候选组成员应 ≥2")
            self.assertEqual(g["status"], "pending")
            self.assertEqual(g["evidence"]["method"], "normalization")
            self.assertIn("normalized_match", g["evidence"])
            for m in g["members"]:
                self.assertIn("name", m)
                self.assertIn("type", m)
                self.assertIn("degree", m)
            self.assertIn("candidate_id", g)
            self.assertIn("suggested_canonical", g)

        member_sets = self._sig(groups)

        # ③ 精确归一化组成组。
        self.assertIn(frozenset({"云图数据", "云图 数据"}), member_sets)

        # ④ 传递闭包成组(A≈B、B≈C → 三成员一组,含 lev2 的 A/C)。
        closure = frozenset({"Acme Corp", "Acme Corp1", "Acme Corp12"})
        self.assertIn(closure, member_sets, "传递闭包应把 A/B/C 并成一组")

        # ⑤ 干扰项不入任何候选组。
        all_members = {name for s in member_sets for name in s}
        self.assertNotIn("完全无关的公司", all_members)

        # ⑥ 队列按证据强度降序。
        strengths = [g["strength"] for g in groups]
        self.assertEqual(strengths, sorted(strengths, reverse=True), "候选队列应按证据强度降序")

        # ⑦ τ_sim / k 具名常量存在(源码可查)。
        self.assertIsInstance(DISAMBIG_SIM_THRESHOLD, float)
        self.assertIsInstance(DISAMBIG_TOPK, int)
        self.assertIsInstance(DISAMBIG_LEVENSHTEIN_MAX, int)

        # ⑧ 魔法数字面量作阈值命中=0(反 Replace Magic Literal):剔除常量定义行后,
        #    源码不得残留任何浮点数字面量紧跟比较运算符(`< 0.9` / `>= 0.3`)。
        source = DISAMBIG_PY.read_text(encoding="utf-8")
        non_def_lines = [
            ln for ln in source.splitlines()
            if not re.match(r"\s*[A-Z_]+\s*=\s*[0-9.]+", ln)
        ]
        magic = re.findall(r"[<>]=?\s*[0-9]+\.[0-9]+", "\n".join(non_def_lines))
        self.assertEqual(magic, [], f"魔法数字面量作阈值命中应=0,发现:{magic}")


# ── AM-1309:人闸不可绕过 · 生成期 amerge=0 + confirm 单节点 + dismiss 持久化 + 幂等 + 批量逐组 ─


class Am1309HumanGateTest(_DisambigBase):
    """declared:候选生成期 amerge 调用=0;confirm 后 canonical 节点数==1;dismiss 后重算
    pending 不含该组;重复 dismiss/confirm 无累积副作用;批量确认 K 组=K 次 merge。"""

    def test_am1309_disambiguation_human_gate_confirm_dismiss_persisted(self):
        # 4 组别名族:A confirm / B dismiss / C+D 批量。
        group_a = ["星尘科技", "星尘 科技"]
        group_b = ["海纳数据", "海纳 数据"]
        group_c = ["甲骨文中国", "甲骨文 中国"]
        group_d = ["微光传媒", "微光 传媒"]
        seeds = [(n, "organization", "d") for grp in (group_a, group_b, group_c, group_d) for n in grp]

        calls: list[tuple] = []

        async def _do():
            rag = await get_lightrag(self.source)
            await _seed(rag, seeds)

            # ── 装 amerge_entities spy(真合仍执行,只计数)。
            original = rag.amerge_entities

            async def _spy(*args, **kwargs):
                calls.append((args, kwargs))
                return await original(*args, **kwargs)

            rag.amerge_entities = _spy

            # ① 候选生成期 amerge 调用=0(人闸左侧:只生成候选,绝无自动合并)。
            candidates0 = await disambiguation.disambiguation_candidates(self.admin, self.source.id)
            gen_calls = len(calls)

            # ② confirm 组 A → 真调 amerge → 合成单节点。
            await disambiguation.confirm_disambiguation(
                self.admin, self.source.id, group_a, canonical="星尘科技"
            )
            after_confirm_calls = len(calls)
            canonical_info = await rag.get_entity_info("星尘科技")
            merged_away_info = await rag.get_entity_info("星尘 科技")

            # ③ 幂等:re-confirm 已合并组 → 无第二次 merge。
            await disambiguation.confirm_disambiguation(
                self.admin, self.source.id, group_a, canonical="星尘科技"
            )
            after_reconfirm_calls = len(calls)

            # ④ dismiss 组 B → 持久化 → 重算 pending 不复现。
            await disambiguation.dismiss_disambiguation(self.admin, self.source.id, group_b)
            candidates1 = await disambiguation.disambiguation_candidates(self.admin, self.source.id)
            # 幂等:re-dismiss 同组无累积。
            await disambiguation.dismiss_disambiguation(self.admin, self.source.id, group_b)
            candidates2 = await disambiguation.disambiguation_candidates(self.admin, self.source.id)

            # ⑤ 批量确认 K=2 组(C+D)→ K 次显式 merge(无一键全合)。
            before_batch_calls = len(calls)
            batch = await disambiguation.batch_confirm_disambiguation(
                self.admin,
                self.source.id,
                [
                    {"members": group_c, "canonical": "甲骨文中国"},
                    {"members": group_d, "canonical": "微光传媒"},
                ],
            )
            after_batch_calls = len(calls)
            c_info = await rag.get_entity_info("甲骨文中国")
            c_gone = await rag.get_entity_info("甲骨文 中国")

            return {
                "candidates0": candidates0,
                "gen_calls": gen_calls,
                "after_confirm_calls": after_confirm_calls,
                "canonical_info": canonical_info,
                "merged_away_info": merged_away_info,
                "after_reconfirm_calls": after_reconfirm_calls,
                "candidates1": candidates1,
                "candidates2": candidates2,
                "before_batch_calls": before_batch_calls,
                "after_batch_calls": after_batch_calls,
                "batch": batch,
                "c_info": c_info,
                "c_gone": c_gone,
            }

        r = _run(_do())

        # ① 候选生成期 amerge 调用=0(人闸不可绕过的核心断言)。
        self.assertEqual(r["gen_calls"], 0, "候选生成绝不得调 amerge_entities(人闸不可绕过)")
        # 生成期确实产出候选组(≥4 组)。
        self.assertGreaterEqual(len(r["candidates0"]), 4)

        # ② confirm → 恰 1 次 merge + canonical 合成单节点。
        self.assertEqual(r["after_confirm_calls"], 1, "confirm 应恰触发一次 amerge")
        self.assertIsNotNone(r["canonical_info"].get("graph_data"), "canonical 节点应存在")
        self.assertIsNone(r["merged_away_info"].get("graph_data"), "被合并成员不应再是独立节点(节点数==1)")

        # ③ 幂等:re-confirm 无第二次 merge。
        self.assertEqual(r["after_reconfirm_calls"], 1, "re-confirm 已合并组不得再触发 merge(幂等)")

        # ④ dismiss 持久化:重算 pending 不含组 B(重算不复现)。
        sigs1 = self._sig(r["candidates1"])
        self.assertNotIn(frozenset(group_b), sigs1, "dismiss 后重算 pending 不得复现该组")
        # 组 A 已合并 → 也不再复现。
        self.assertNotIn(frozenset(group_a), sigs1)
        # 幂等 re-dismiss:仍不复现,无累积异常。
        sigs2 = self._sig(r["candidates2"])
        self.assertNotIn(frozenset(group_b), sigs2)

        # ⑤ 批量 K=2 组 → 恰 2 次显式 merge(逐组,无一键全合)。
        batch_merge_calls = r["after_batch_calls"] - r["before_batch_calls"]
        self.assertEqual(batch_merge_calls, 2, "批量确认 K 组应=K 次显式 merge")
        self.assertEqual(r["batch"]["confirmed_count"], 2)
        self.assertIsNotNone(r["c_info"].get("graph_data"))
        self.assertIsNone(r["c_gone"].get("graph_data"))


# ── AM-1315:消歧 embedding 近邻 · 能用级(embedding/LLM 门控)────────────────────────────


class Am1315EmbeddingNeighborTest(_DisambigBase):
    """declared:构造近义/别名实体对 → embedding 近邻候选组 present(≥1)含 evidence.sim_score
    (≥τ_sim);类型不兼容对不误入候选;两路合并去重后无重复候选组。"""

    def test_am1315_disambiguation_embedding_neighbor_live(self):
        if os.environ.get("RUN_GRAPH_LLM_TESTS", "1") == "0":
            self.skipTest("RUN_GRAPH_LLM_TESTS=0(跳过真 embedding 近邻)")

        async def _do():
            rag = await get_lightrag(self.source)
            await _seed(
                rag,
                [
                    # embedding 近邻对(高 token 重叠,归一化不成组:lev>k)→ 同类 → 应入候选。
                    ("腾讯科技", "organization", "深圳互联网公司"),
                    ("腾讯科技集团", "organization", "深圳互联网集团"),
                    # 类型不兼容对(文本相近但 person vs organization)→ 不得误入候选。
                    ("腾讯", "person", "创始人物"),
                    # 归一化路对照(内部空格)→ 用于验两路合并去重。
                    ("蓝鲸网络", "organization", "x"),
                    ("蓝鲸 网络", "organization", "y"),
                ],
            )
            return await disambiguation.disambiguation_candidates(
                self.admin, self.source.id, include_embedding=True
            )

        groups = _run(_do())

        # 拆出 embedding 路 / 归一化路。
        embed_groups = [g for g in groups if g["evidence"]["method"] == "embedding"]
        norm_groups = [g for g in groups if g["evidence"]["method"] == "normalization"]

        # ① embedding 近邻候选组 present(≥1)含 evidence.sim_score ≥ τ_sim。
        self.assertGreaterEqual(len(embed_groups), 1, "真 embedding 应生成 ≥1 近邻候选(非'接受但生成不出')")
        for g in embed_groups:
            self.assertIn("sim_score", g["evidence"])
            self.assertGreaterEqual(g["evidence"]["sim_score"], DISAMBIG_SIM_THRESHOLD)
            self.assertGreaterEqual(len(g["members"]), 2)

        # ② 类型不兼容对(腾讯[person] × 腾讯科技[organization])不误入候选。
        member_sets = self._sig(groups)
        for s in member_sets:
            self.assertFalse(
                {"腾讯", "腾讯科技"}.issubset(s) or {"腾讯", "腾讯科技集团"}.issubset(s),
                f"类型不兼容对不得误入候选:{s}",
            )

        # ③ 两路合并去重后无重复候选组(signature 唯一)。
        signatures = [g["signature"] for g in groups]
        self.assertEqual(len(signatures), len(set(signatures)), "两路合并去重后候选组 signature 应唯一")

        # ④ 归一化路仍在(蓝鲸网络 组),证明两路合并。
        self.assertIn(frozenset({"蓝鲸网络", "蓝鲸 网络"}), self._sig(norm_groups))


if __name__ == "__main__":
    unittest.main()

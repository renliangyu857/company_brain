"""Feature 013 · GraphRAG 治理与画像 · T5 簇(大图谱:分页 + 子图下钻 + per-workspace 锁,
考卷 specs/013-graphrag-curation-portrait/acceptance-manifest.md AM-1316/1317/1318,
MANIFEST-LOCK 2d1595ad)。

验收哲学(spec §7.4 / §7.6 / FR-355/356/357):大图谱可用性 =
- **AM-1316 分页替换 200 硬截断**:graph_detail 支持 page/page_size(具名常量 CURATION_PAGE_SIZE),
  逐页拉取覆盖全部实体无丢(拼接全页 == 全量),200 硬编码移除(魔法数字面量作硬上限命中=0)。
- **AM-1317 子图下钻**:以某实体聚焦下钻,只返邻域局部子图(节点数 < 全图 N,脱离全图平铺),
  深度可调(max_depth=1 vs =2 返回节点数不同)。
- **AM-1318 per-workspace 锁**:同 workspace 并发冷启动 → LightRAG 构造 == 1(单实例);
  不同 workspace 并发冷启动 → 各建 1 实例且不串行(锁 key=workspace);热路径缓存命中不进锁
  (锁 acquire == 0)。

载体:AM-1316/1317 真 postgres + LightRAG(照抄 011/012/T0/T3 tests setUp,种子用
ainsert_custom_kg 单批直灌不过 LLM);AM-1318 确定性并发(patch LightRAG 构造 + asyncio.gather,
不触真 DB/网络)。
"""

import asyncio
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from uuid import uuid4

import graph_rag.core.graph_curation as graph_curation
import graph_rag.core.lightrag_service as lightrag_service
from graph_rag.core.graph_curation import (
    CURATION_PAGE_SIZE,
    SUBGRAPH_DEFAULT_DEPTH,
    graph_detail,
    subgraph,
)
from graph_rag.core.lightrag_service import get_lightrag
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection
from graph_rag.db.migrations import migrate_database

_GRAPH_CURATION_PY = Path(graph_curation.__file__)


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


class _RealGraphBase(unittest.TestCase):
    def setUp(self) -> None:
        tag = uuid4().hex[:8]
        self.admin = UserContext(user_id=f"admin-{tag}", username=f"admin-{tag}", is_admin=True)
        self.source = _run(create_source(self.admin, f"t5-{tag}", "public"))

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)


# ── AM-1316:分页替换 200 硬截断 ───────────────────────────────────────────────────────


class Am1316PaginationTest(_RealGraphBase):
    """declared:> page_size 实体 → 第 1 页 == page_size 条 + has_more == true;逐页拉取覆盖
    全部实体(union == 总数,无丢);实体 ≤ page_size → 单页无 has_more;max_nodes=200 硬编码
    命中=0;page_size 具名常量存在。"""

    def test_am1316_pagination_replaces_200_hardcap(self):
        # 建 N=7 实体的 source(> 测试用 page_size=3),验分页逐页无丢。
        names = [f"实体{i:02d}" for i in range(7)]

        async def _do():
            rag = await get_lightrag(self.source)
            await _seed(rag, [(n, "organization", f"desc-{n}") for n in names], [])
            page0 = await graph_detail(self.admin, self.source.id, page=0, page_size=3)
            page1 = await graph_detail(self.admin, self.source.id, page=1, page_size=3)
            page2 = await graph_detail(self.admin, self.source.id, page=2, page_size=3)
            # 实体 ≤ page_size(大 page_size)→ 单页无 has_more。
            single = await graph_detail(self.admin, self.source.id, page=0, page_size=100)
            return page0, page1, page2, single

        page0, page1, page2, single = _run(_do())

        # ① 第 1 页 == page_size(3)条 + has_more == true(还有更多,非终点)。
        self.assertEqual(len(page0["entities"]), 3, "第 1 页应恰好 page_size 条")
        self.assertTrue(page0["has_more"], "> page_size 时第 1 页应 has_more=true")
        self.assertEqual(page0["total_entities"], 7)

        # ② 逐页拉取覆盖全部实体(union == 总数,无丢)。
        got = set()
        for pg in (page0, page1, page2):
            got.update(e["name"] for e in pg["entities"])
        self.assertEqual(got, set(names), f"逐页拼接应 == 全量,无丢:{got}")
        # 页大小逐页恒定(除末页):3 + 3 + 1 == 7。
        self.assertEqual(len(page2["entities"]), 1, "末页应为剩余 1 条")
        self.assertFalse(page2["has_more"], "末页 has_more 应为 false")

        # ③ 实体 ≤ page_size → 单页无 has_more(不误报还有更多)。
        self.assertEqual(len(single["entities"]), 7)
        self.assertFalse(single["has_more"], "全部实体在单页内时 has_more 应为 false")

        # ④ page_size 具名常量存在(源码可查),非散落魔法数。
        self.assertIsInstance(CURATION_PAGE_SIZE, int)
        self.assertGreater(CURATION_PAGE_SIZE, 0)

        # ⑤ 200 硬编码硬上限移除(命中=0):源码不再有 `max_nodes=200` / `max_nodes: int = 200`。
        source_text = _GRAPH_CURATION_PY.read_text(encoding="utf-8")
        self.assertNotIn("max_nodes=200", source_text, "200 硬截断应移除(改具名常量分页)")
        self.assertNotIn("max_nodes: int = 200", source_text, "graph_detail 不得再以 200 作硬上限默认参数")
        self.assertNotIn("= 200", source_text, "graph_detail 不得散落 200 硬上限字面量")


# ── AM-1317:子图下钻·只返邻域脱离全图 ─────────────────────────────────────────────────


class Am1317SubgraphDrilldownTest(_RealGraphBase):
    """declared:下钻返回节点数 < 全图 N(只邻域);子图含中心实体 present;max_depth=1 与 =2
    返回节点数不同(深度可调可观察);下钻不触发全图平铺(不返回全部 N 节点)。"""

    def test_am1317_subgraph_drilldown_neighborhood_only(self):
        # 全图:一条链 焦点→邻A→远B→更远C(4 节点)+ 3 个与焦点无关的孤立节点(全图 N=7)。
        # 下钻焦点:depth=1 → {焦点,邻A};depth=2 → {焦点,邻A,远B};均 < 全图 N。
        async def _do():
            rag = await get_lightrag(self.source)
            await _seed(
                rag,
                [
                    ("焦点", "organization", "中心"),
                    ("邻A", "organization", "1 跳"),
                    ("远B", "organization", "2 跳"),
                    ("更远C", "organization", "3 跳"),
                    ("孤岛X", "organization", "无关"),
                    ("孤岛Y", "organization", "无关"),
                    ("孤岛Z", "organization", "无关"),
                ],
                [
                    ("焦点", "邻A", "直连", "直连", 0.9),
                    ("邻A", "远B", "二级", "二级", 0.8),
                    ("远B", "更远C", "三级", "三级", 0.7),
                ],
            )
            full = await graph_detail(self.admin, self.source.id, page=0, page_size=1000)
            depth1 = await subgraph(self.admin, self.source.id, "焦点", max_depth=1)
            depth2 = await subgraph(self.admin, self.source.id, "焦点", max_depth=2)
            return full, depth1, depth2

        full, depth1, depth2 = _run(_do())

        full_n = full["total_entities"]
        self.assertGreaterEqual(full_n, 7, "全图应含全部 7 实体")

        # ① 下钻只返邻域:节点数 < 全图 N(脱离全图平铺,不返回全部 N 节点)。
        self.assertLess(depth1["node_count"], full_n, "depth=1 下钻应只返邻域 < 全图")
        self.assertLess(depth2["node_count"], full_n, "depth=2 下钻应只返邻域 < 全图")

        # ② 子图含中心实体 present。
        d1_names = {n["name"] for n in depth1["nodes"]}
        d2_names = {n["name"] for n in depth2["nodes"]}
        self.assertIn("焦点", d1_names, "下钻子图应含中心实体")
        self.assertIn("焦点", d2_names, "下钻子图应含中心实体")
        # 无关孤岛不入焦点邻域(证"只邻域"非全图平铺)。
        self.assertNotIn("孤岛X", d2_names, "无关孤岛不应出现在焦点邻域子图")

        # ③ 深度可调可观察:max_depth=2 邻域比 =1 更宽(节点数不同,depth2 覆盖更远节点)。
        self.assertNotEqual(
            depth1["node_count"], depth2["node_count"],
            f"深度应可调:depth1={depth1['node_count']} depth2={depth2['node_count']} 不应相等",
        )
        self.assertGreater(depth2["node_count"], depth1["node_count"], "更大深度应覆盖更宽邻域")
        # depth=2 触达 2 跳节点 远B(depth=1 未触达)。
        self.assertIn("远B", d2_names, "depth=2 应触达 2 跳实体 远B")
        self.assertNotIn("远B", d1_names, "depth=1 不应触达 2 跳实体 远B")

        # ④ 默认深度具名常量存在(非魔法数)。
        self.assertIsInstance(SUBGRAPH_DEFAULT_DEPTH, int)
        self.assertGreaterEqual(SUBGRAPH_DEFAULT_DEPTH, 1)


# ── AM-1318:per-workspace 锁·同 ws 单实例 + 不同 ws 不串行 + 热路径无锁 ───────────────────

_INIT_DELAY = 0.05  # initialize_storages 睡眠窗口:制造并发交错,证不同 ws 冷启动重叠(不串行)。


class _FakeLightRAG:
    """计数构造次数 + 用 initialize_storages 的 sleep 窗口暴露并发重叠(max_active)。"""

    construct_count = 0
    active = 0
    max_active = 0

    def __init__(self, **kwargs):
        type(self).construct_count += 1
        self.workspace = kwargs.get("workspace")

    async def initialize_storages(self):
        cls = type(self)
        cls.active += 1
        cls.max_active = max(cls.max_active, cls.active)
        await asyncio.sleep(_INIT_DELAY)
        cls.active -= 1

    @classmethod
    def reset(cls):
        cls.construct_count = 0
        cls.active = 0
        cls.max_active = 0


def _fake_embedding_func(**kwargs):
    return object()


def _fake_symbols():
    # (LightRAG, QueryParam, complete, embed, EmbeddingFunc) —— get_lightrag 只用第 1、5 个。
    return _FakeLightRAG, None, None, None, _fake_embedding_func


_FAKE_SETTINGS = SimpleNamespace(agent_model="fake-model", embedding_model="fake-embed", embedding_dimensions=8)


class Am1318PerWorkspaceLockTest(unittest.TestCase):
    """declared:同 ws N 并发 → 构造调用 == 1(单实例);不同 ws M 并发 → 构造调用 == M(各建 1)
    且非串行(锁 key=workspace);热路径缓存命中 → 不进锁(锁 acquire 计数 = 0)。"""

    def setUp(self) -> None:
        # 重置模块级缓存 / 锁字典 + fake 计数(全局态跨测试污染防护)。
        lightrag_service._instances.clear()
        lightrag_service._workspace_locks.clear()
        _FakeLightRAG.reset()
        self._patches = [
            patch.object(lightrag_service, "_load_lightrag_symbols", _fake_symbols),
            patch.object(lightrag_service, "get_settings", lambda: _FAKE_SETTINGS),
            patch.object(lightrag_service, "_configure_postgres_env", lambda: None),
            patch.object(lightrag_service, "_working_dir", lambda: "."),
            patch.object(lightrag_service, "_resolve_source_addon_params", lambda source: None),
        ]
        for p in self._patches:
            p.start()

    def tearDown(self) -> None:
        for p in self._patches:
            p.stop()
        lightrag_service._instances.clear()
        lightrag_service._workspace_locks.clear()

    @staticmethod
    def _source(workspace: str):
        return SimpleNamespace(id=workspace, workspace=workspace, name=workspace)

    def test_am1318_per_workspace_lock_concurrent_cold_start(self):
        # ── ① 同 workspace N 并发冷启动 → LightRAG 构造 == 1(双检串行建单实例,不建 N 个)──
        async def _same_ws():
            src = self._source("ws-same")
            results = await asyncio.gather(*[get_lightrag(src) for _ in range(5)])
            return results

        results = _run(_same_ws())
        self.assertEqual(_FakeLightRAG.construct_count, 1, "同 ws 5 并发冷启动应只构造 1 个实例")
        # 5 个并发调用拿到的是同一实例(单实例)。
        self.assertEqual(len({id(r) for r in results}), 1, "同 ws 并发应返回同一实例对象")

        # ── ② 不同 workspace M 并发冷启动 → 各建 1 实例(构造 == M)且不串行(锁 key=workspace)──
        _FakeLightRAG.reset()
        lightrag_service._instances.clear()
        lightrag_service._workspace_locks.clear()

        async def _diff_ws():
            srcs = [self._source(f"ws-{i}") for i in range(3)]
            return await asyncio.gather(*[get_lightrag(s) for s in srcs])

        diff_results = _run(_diff_ws())
        self.assertEqual(_FakeLightRAG.construct_count, 3, "不同 ws 并发应各建 1 实例(构造 == M)")
        self.assertEqual(len({id(r) for r in diff_results}), 3, "不同 ws 应得各自独立实例")
        # 不串行:3 个不同 ws 的构造在 initialize_storages sleep 窗口内重叠(max_active > 1)。
        # 全局单锁会把它们串行化(max_active == 1);per-workspace 锁允许并发(max_active > 1)。
        self.assertGreater(
            _FakeLightRAG.max_active, 1,
            "不同 workspace 冷启动应可并发(锁 key=workspace),不再全局串行",
        )

        # ── ③ 热路径缓存命中 → 不进锁(锁 acquire 计数 = 0)──────────────────────────────
        # spy _get_workspace_lock:冷启动才调用它取锁;热路径(缓存命中)在入口提前返回不调用。
        lock_calls: list[str] = []
        real_get_lock = lightrag_service._get_workspace_lock

        def _spy_get_lock(workspace: str):
            lock_calls.append(workspace)
            return real_get_lock(workspace)

        _FakeLightRAG.reset()
        lightrag_service._instances.clear()
        lightrag_service._workspace_locks.clear()

        async def _hot_path():
            src = self._source("ws-hot")
            with patch.object(lightrag_service, "_get_workspace_lock", _spy_get_lock):
                await get_lightrag(src)              # 冷启动:进锁取锁一次
                cold_calls = len(lock_calls)
                lock_calls.clear()
                for _ in range(4):                   # 热路径:缓存命中,提前返回不进锁
                    await get_lightrag(src)
                return cold_calls, list(lock_calls)

        cold_calls, hot_calls = _run(_hot_path())
        self.assertEqual(cold_calls, 1, "冷启动应取锁 1 次")
        self.assertEqual(hot_calls, [], "热路径缓存命中不得进锁(锁 acquire 计数 = 0)")
        self.assertEqual(_FakeLightRAG.construct_count, 1, "热路径不应重复构造实例")


if __name__ == "__main__":
    unittest.main()

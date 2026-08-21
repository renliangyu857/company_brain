"""Feature 012 · GraphRAG 领域建图 · T1 簇(考卷 specs/012-graphrag-domain-graphing/acceptance-manifest.md
AM-701~706,MANIFEST-LOCK 02d55526fd948dea)。

G-5 心脏:领域 schema = 每个 source 可绑定的模板(`schema_profile_id`)。`get_lightrag(source)` 按绑定
profile 构造 `LightRAG(..., addon_params={entity_types_guidance, entity_extraction_examples})` 注入该
workspace 实例;未绑定 / generic(出厂 fallback)→ 不传 addon_params(出厂 11 类,零回归)。

- AM-701(确定性 spy):绑 customer_profile 的 source → 构造 LightRAG 传 addon_params(两键 = 绑定 profile 值);
  未绑定 source → 不传 addon_params(键 present 数=0)。
- AM-702(组合维度):profile 库 ≥3 命名(generic/customer_profile/due_diligence),各含类型集 + few-shot;
  逐 profile 断齐备(customer 含"客户"+"供应商",due_diligence 含"关联方/股东/合规",generic 落回出厂)。
- AM-703(隔离):两 source 绑不同 profile → 各自 addon_params 互不串。
- AM-704(LLM 门控):customer_profile 真抽取 → 客户 vs 供应商类型分立黄金集 K≥6(门控关时 skip)。
- AM-705(LLM 门控):同输入,generic vs customer profile → 抽取类型分布可观察差异(门控关时 skip)。
- AM-706(确定性 spy):改 source schema profile 仅后续入图生效、不回溯重抽既有文档(re-ingest 调用=0 +
  显式 forward-only 提示)。

确定性簇(701/702/703/706)不跑 LLM(spy/patch + profile 库结构断言);LLM 簇(704/705)RUN_GRAPH_LLM_TESTS 门控。
"""

import asyncio
import os
import unittest
from uuid import uuid4
from unittest import mock

import graph_rag.core.lightrag_service as lightrag_service
from graph_rag.core import domain_profiles
from graph_rag.core.domain_profiles import (
    PROFILES,
    build_addon_params,
    change_source_schema_profile,
    get_source_schema_profile_id,
    set_source_schema_profile,
)
from graph_rag.core.sources import create_source
from graph_rag.core.types import UserContext
from graph_rag.http.routes.sources import UpdateSourceRequest, update_source_route
from graph_rag.db import get_connection
from graph_rag.db.migrations import migrate_database


def setUpModule() -> None:
    # 012 迁移:graph_sources 加 metadata jsonb(存 schema_profile_id)。幂等,确保列存在。
    migrate_database()


def _run(coro):
    return asyncio.run(coro)


def _spy_symbols(capture: list):
    """patch lightrag_service._load_lightrag_symbols → FakeLightRAG 捕获构造 kwargs(不跑真 LightRAG)。"""

    class FakeLightRAG:
        def __init__(self, **kwargs):
            capture.append(kwargs)

        async def initialize_storages(self):
            return None

    def _fake_embedding_func(**kwargs):
        return None

    def _fake_load_symbols():
        return FakeLightRAG, None, None, None, _fake_embedding_func

    return _fake_load_symbols


def _construct_kwargs_for(source) -> dict:
    """清缓存 → 用 spy 构造 get_lightrag → 返回捕获的 LightRAG 构造 kwargs。"""
    capture: list = []
    lightrag_service._instances.pop(source.workspace, None)
    with mock.patch.object(lightrag_service, "_load_lightrag_symbols", _spy_symbols(capture)):
        _run(lightrag_service.get_lightrag(source))
    lightrag_service._instances.pop(source.workspace, None)
    assert capture, "LightRAG 构造未被调用"
    return capture[0]


def _delete_source(source_id: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM graph_documents WHERE source_id = %s", (source_id,))
            cursor.execute("DELETE FROM graph_sources WHERE id = %s", (source_id,))
        connection.commit()


class Am701SourceProfileBindingTest(unittest.TestCase):
    """AM-701:绑 customer_profile 的 source → get_lightrag 传 addon_params 两键 = 绑定 profile 值;
    未绑定 source → 不传 addon_params(键 present 数=0)。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am701-{uuid4().hex[:8]}", username="am701", is_admin=True)
        self.bound = _run(create_source(self.user, f"am701-bound-{uuid4().hex[:8]}", "private"))
        self.unbound = _run(create_source(self.user, f"am701-unbound-{uuid4().hex[:8]}", "private"))
        set_source_schema_profile(self.bound.id, "customer_profile")

    def tearDown(self) -> None:
        _delete_source(self.bound.id)
        _delete_source(self.unbound.id)

    def test_am701_source_profile_binding_injects_addon_params(self):
        # 绑定 customer_profile 的 source → addon_params 两键 present 且 = 绑定 profile 值。
        bound_kwargs = _construct_kwargs_for(self.bound)
        self.assertIn("addon_params", bound_kwargs, "绑定 profile 的 source 应传 addon_params")
        ap = bound_kwargs["addon_params"]
        self.assertIn("entity_types_guidance", ap)
        self.assertIn("entity_extraction_examples", ap)
        # = 该 profile 值(非出厂 11 类):类型集含客户/供应商业务词,few-shot 非空 list。
        expected = build_addon_params("customer_profile")
        self.assertEqual(ap["entity_types_guidance"], expected["entity_types_guidance"])
        self.assertEqual(ap["entity_extraction_examples"], expected["entity_extraction_examples"])
        self.assertIn("客户", ap["entity_types_guidance"])
        self.assertIn("供应商", ap["entity_types_guidance"])
        self.assertIsInstance(ap["entity_extraction_examples"], list)
        self.assertGreaterEqual(len(ap["entity_extraction_examples"]), 1)
        # 非出厂默认(与 generic/出厂 11 类不等价)。
        self.assertNotIn("NaturalObject", ap["entity_types_guidance"])

        # 未绑定的 source → addon_params 键 present 数=0(出厂默认,零回归)。
        unbound_kwargs = _construct_kwargs_for(self.unbound)
        self.assertEqual(
            sum(1 for k in unbound_kwargs if k == "addon_params"),
            0,
            "未绑定 source 不得传 addon_params(出厂默认)",
        )


class Am702ProfileLibraryTest(unittest.TestCase):
    """AM-702(组合维度):profile 库 declared ≥3 命名 profile,各含类型集 + few-shot;逐 profile 断齐备。"""

    def test_am702_profile_library_at_least_three_named_ssot(self):
        # profile 库条目数 ≥3(防单 profile 坍缩)。
        self.assertGreaterEqual(len(PROFILES), 3, "profile 库应 declared ≥3 命名 profile")
        # 三命名 profile id present。
        for pid in ("generic", "customer_profile", "due_diligence"):
            self.assertIn(pid, PROFILES, f"profile 库缺 {pid}")

        # 各 profile 含 entity_types_guidance(str 非空)+ entity_extraction_examples(list)。
        for pid, profile in PROFILES.items():
            self.assertIsInstance(profile["entity_types_guidance"], str, f"{pid} guidance 非 str")
            self.assertTrue(profile["entity_types_guidance"].strip(), f"{pid} guidance 空")
            self.assertIsInstance(profile["entity_extraction_examples"], list, f"{pid} examples 非 list")

        # customer_profile 类型集含"客户"与"供应商"两业务类型词(可分立的前提)。
        cust_guidance = PROFILES["customer_profile"]["entity_types_guidance"]
        self.assertIn("客户", cust_guidance)
        self.assertIn("供应商", cust_guidance)

        # due_diligence 含"关联方/股东/合规"类词。
        dd_guidance = PROFILES["due_diligence"]["entity_types_guidance"]
        self.assertIn("关联方", dd_guidance)
        self.assertIn("股东", dd_guidance)
        self.assertIn("合规", dd_guidance)

        # generic = 出厂 fallback:build_addon_params 落回 None(等价出厂 11 类,不注入);guidance 含出厂类型。
        self.assertTrue(PROFILES["generic"].get("is_fallback"), "generic 应标 fallback")
        self.assertIsNone(build_addon_params("generic"), "generic 应落回出厂默认(不注入 addon_params)")
        generic_guidance = PROFILES["generic"]["entity_types_guidance"]
        self.assertIn("Organization", generic_guidance)
        self.assertIn("Person", generic_guidance)
        # domain profile(非 fallback)→ build_addon_params 非 None(两键齐)。
        for pid in ("customer_profile", "due_diligence"):
            ap = build_addon_params(pid)
            self.assertIsNotNone(ap, f"{pid} 应产 addon_params")
            self.assertIn("entity_types_guidance", ap)
            self.assertIn("entity_extraction_examples", ap)


class Am703IsolationTest(unittest.TestCase):
    """AM-703:两 source 绑不同 profile(customer_profile / generic)→ addon_params 互不串。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am703-{uuid4().hex[:8]}", username="am703", is_admin=True)
        self.cust = _run(create_source(self.user, f"am703-cust-{uuid4().hex[:8]}", "private"))
        self.gen = _run(create_source(self.user, f"am703-gen-{uuid4().hex[:8]}", "private"))
        set_source_schema_profile(self.cust.id, "customer_profile")
        set_source_schema_profile(self.gen.id, "generic")

    def tearDown(self) -> None:
        _delete_source(self.cust.id)
        _delete_source(self.gen.id)

    def test_am703_per_source_addon_params_isolation(self):
        cust_kwargs = _construct_kwargs_for(self.cust)
        gen_kwargs = _construct_kwargs_for(self.gen)

        # customer 实例得客户/供应商词表。
        self.assertIn("addon_params", cust_kwargs)
        cust_guidance = cust_kwargs["addon_params"]["entity_types_guidance"]
        self.assertIn("客户", cust_guidance)
        self.assertIn("供应商", cust_guidance)

        # generic 实例(出厂 fallback)不得该词表 → 无 addon_params。
        self.assertNotIn("addon_params", gen_kwargs, "generic(fallback)不应注入 addon_params")

        # 两实例 addon_params 不相等(交叉污染=0):customer 有、generic 无。
        self.assertNotEqual(
            cust_kwargs.get("addon_params"),
            gen_kwargs.get("addon_params"),
            "两 source addon_params 应互不串",
        )
        # generic 实例的 addon_params(不存在)不含"客户"业务词(隔离成立)。
        self.assertIsNone(gen_kwargs.get("addon_params"))


class Am704CustomerTypeSplitGoldenTest(unittest.TestCase):
    """AM-704(LLM 门控):绑 customer_profile 真抽取 → 客户 vs 供应商类型分立黄金集 K≥6。"""

    # 黄金集:K≥6 标注片段(含边界:双角色公司、对接人 vs 组织歧义),每条 (实体, 期望类型)。
    _GOLDEN = [
        ("风行科技", "客户"),      # 采购方
        ("鼎盛电子", "供应商"),    # 供货方
        ("蓝海物流", "客户"),      # 采购方(服务)
        ("锐进机械", "供应商"),    # 供货方(设备)
        ("恒通贸易", "供应商"),    # 边界:双角色公司(在本文语境先作供应商)
        ("李强", "人员"),          # 边界:对接人(人员)非组织
        ("王敏", "人员"),          # 供应商联系人
    ]

    _TEXT = (
        "风行科技向本公司采购一批服务器,采购方对接人为李强。\n"
        "本公司从鼎盛电子采购芯片,鼎盛电子的销售负责人是王敏。\n"
        "蓝海物流向本公司采购仓储管理服务。\n"
        "锐进机械向本公司供应数控机床设备。\n"
        "恒通贸易向本公司供应原材料,同时也向本公司采购成品。\n"
    )

    def setUp(self) -> None:
        if os.environ.get("RUN_GRAPH_LLM_TESTS", "1") == "0":
            self.skipTest("RUN_GRAPH_LLM_TESTS=0(跳过慢 LLM 抽取黄金集)")
        self.user = UserContext(user_id=f"am704-{uuid4().hex[:8]}", username="am704", is_admin=True)
        self.source = _run(create_source(self.user, f"am704-src-{uuid4().hex[:8]}", "private"))
        set_source_schema_profile(self.source.id, "customer_profile")

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.source.id)

    def _ingest_and_read_types(self) -> dict:
        from graph_rag.core.documents import create_text_document, process_document_ingest

        doc = _run(create_text_document(self.user, self.source.id, self._TEXT, title="am704.txt"))
        _run(process_document_ingest(self.source, doc.id, doc.content_text))
        rag = _run(lightrag_service.get_lightrag(self.source))
        kg = _run(rag.get_knowledge_graph("*", max_nodes=2000))
        name_to_type: dict[str, str] = {}
        for node in kg.nodes:
            props = node.properties or {}
            etype = props.get("entity_type")
            ename = props.get("entity_id") or props.get("entity_name")
            if ename is None and node.labels:
                ename = node.labels[0]
            if ename is not None:
                name_to_type[str(ename)] = etype
        return name_to_type

    def test_am704_customer_profile_type_split_golden(self):
        self.assertGreaterEqual(len(self._GOLDEN), 6, "黄金集 declared K≥6")
        name_to_type = self._ingest_and_read_types()
        all_types = {t for t in name_to_type.values() if t}

        # 客户/供应商类型分立可证:两类型均出现在图里(不是都 Organization)。
        self.assertIn("客户", all_types, "应出现 entity_type==客户(采购方分立)")
        self.assertIn("供应商", all_types, "应出现 entity_type==供应商(供货方分立)")

        # 按 type==客户 可筛出客户子集(非空)。
        clients = [n for n, t in name_to_type.items() if t == "客户"]
        self.assertGreaterEqual(len(clients), 1, "按 type==客户 应可筛出条数 ≥1")

        # 至少 1 客户实体 + 1 供应商实体类型正确落位。
        client_ok = any(name_to_type.get(n) == "客户" for n, exp in self._GOLDEN if exp == "客户")
        supplier_ok = any(name_to_type.get(n) == "供应商" for n, exp in self._GOLDEN if exp == "供应商")
        self.assertTrue(client_ok, "至少 1 采购方实体 type==客户")
        self.assertTrue(supplier_ok, "至少 1 供货方实体 type==供应商")

        # 黄金集准确率 ≥80%(仅统计被抽出的黄金实体)。
        matched = 0
        counted = 0
        for name, expected in self._GOLDEN:
            got = name_to_type.get(name)
            if got is None:
                continue
            counted += 1
            if got == expected:
                matched += 1
        self.assertGreater(counted, 0, "黄金实体应至少被抽出若干")
        accuracy = matched / counted
        self.assertGreaterEqual(accuracy, 0.8, f"类型抽取准确率应 ≥80%(实际 {accuracy:.2f})")

        # 失败态:client/supplier **均落** Organization(类型分立整体坍缩,schema 未生效)命中应=0。
        # 逐条个别边界误分类由上面 ≥80% 准确率兜(manifest 已容忍),此处只钉"全体坍缩"的系统失败态。
        org_labels = {"Organization", "organization", "组织"}
        extracted_cs = [
            name_to_type.get(name)
            for name, expected in self._GOLDEN
            if expected in ("客户", "供应商") and name_to_type.get(name) is not None
        ]
        all_collapsed_to_org = bool(extracted_cs) and all(t in org_labels for t in extracted_cs)
        org_collapse_failure_hits = 1 if all_collapsed_to_org else 0
        self.assertEqual(
            org_collapse_failure_hits, 0,
            "客户/供应商均落 Organization 的失败态命中应=0(类型分立须生效)",
        )


class Am705GenericVsCustomerDistributionTest(unittest.TestCase):
    """AM-705(LLM 门控):同一供销名单文本入 generic vs customer 两 source → 类型分布可观察差异。"""

    _TEXT = (
        "风行科技向本公司采购一批服务器。\n"
        "本公司从鼎盛电子采购芯片。\n"
        "锐进机械向本公司供应数控机床设备。\n"
    )

    def setUp(self) -> None:
        if os.environ.get("RUN_GRAPH_LLM_TESTS", "1") == "0":
            self.skipTest("RUN_GRAPH_LLM_TESTS=0(跳过慢 LLM 抽取分布差异)")
        self.user = UserContext(user_id=f"am705-{uuid4().hex[:8]}", username="am705", is_admin=True)
        self.gen = _run(create_source(self.user, f"am705-gen-{uuid4().hex[:8]}", "private"))
        self.cust = _run(create_source(self.user, f"am705-cust-{uuid4().hex[:8]}", "private"))
        set_source_schema_profile(self.gen.id, "generic")
        set_source_schema_profile(self.cust.id, "customer_profile")

    def tearDown(self) -> None:
        _run(lightrag_service.finalize_lightrag_instances())
        _delete_source(self.gen.id)
        _delete_source(self.cust.id)

    def _distinct_types(self, source) -> set:
        from graph_rag.core.documents import create_text_document, process_document_ingest

        doc = _run(create_text_document(self.user, source.id, self._TEXT, title="am705.txt"))
        _run(process_document_ingest(source, doc.id, doc.content_text))
        rag = _run(lightrag_service.get_lightrag(source))
        kg = _run(rag.get_knowledge_graph("*", max_nodes=2000))
        return {(n.properties or {}).get("entity_type") for n in kg.nodes if (n.properties or {}).get("entity_type")}

    def test_am705_generic_vs_customer_type_distribution_diff(self):
        gen_types = self._distinct_types(self.gen)
        cust_types = self._distinct_types(self.cust)

        # customer 库 distinct entity_type 含"客户"或"供应商";generic 库不含该二业务类型。
        self.assertTrue(
            ("客户" in cust_types) or ("供应商" in cust_types),
            "customer 库应出现客户/供应商业务类型",
        )
        self.assertNotIn("客户", gen_types, "generic 库不应出现客户业务类型")
        self.assertNotIn("供应商", gen_types, "generic 库不应出现供应商业务类型")

        # 两库同输入类型分布不相等(schema 生效可证)。
        self.assertNotEqual(gen_types, cust_types, "同输入两 profile 类型分布应可观察不同")


class Am706SchemaChangeForwardOnlyTest(unittest.TestCase):
    """AM-706:source 已入文档后改 schema_profile_id → 不触发已入文档 re-ingest(=0)+ 显式 forward-only 提示。"""

    def setUp(self) -> None:
        self.user = UserContext(user_id=f"am706-{uuid4().hex[:8]}", username="am706", is_admin=True)
        self.source = _run(create_source(self.user, f"am706-src-{uuid4().hex[:8]}", "private"))
        set_source_schema_profile(self.source.id, "generic")
        # 模拟"已入 1 文档"(直插既有 ready 文档行,避免跑 LLM;change 不得触碰它)。
        self.doc_id = str(uuid4())
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute(
                    """
                    INSERT INTO graph_documents
                      (id, source_id, original_filename, file_type, status, content_text, metadata, uploaded_by)
                    VALUES (%s, %s, %s, 'text', 'ready', %s, %s, %s)
                    """,
                    (self.doc_id, self.source.id, "existing.txt", "已入文档内容",
                     '{"entity_type_snapshot": "generic"}', self.user.user_id),
                )
            connection.commit()

    def tearDown(self) -> None:
        _delete_source(self.source.id)

    def _doc_metadata(self) -> dict:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT metadata FROM graph_documents WHERE id = %s", (self.doc_id,))
                row = cursor.fetchone()
        return row["metadata"] if row else {}

    def test_am706_schema_change_forward_only_no_retro_reingest(self):
        meta_before = self._doc_metadata()

        # spy:改 profile 期间对既有文档的 re-ingest/重灌/删除调用数应=0。
        reingest_calls: list = []

        async def spy_insert(*args, **kwargs):
            reingest_calls.append(("insert", args))

        async def spy_delete(*args, **kwargs):
            reingest_calls.append(("delete", args))

        with mock.patch.object(lightrag_service, "insert_document", spy_insert), \
                mock.patch.object(lightrag_service, "delete_document", spy_delete):
            response = change_source_schema_profile(self.source.id, "customer_profile")

        # ① re-ingest 调用数=0(不回溯重抽既有文档)。
        self.assertEqual(len(reingest_calls), 0, "改 profile 不得触发既有文档 re-ingest/重灌/删除")

        # ② 响应含显式 forward-only 提示标记 present(非静默)。
        self.assertTrue(response.get("forward_only"), "响应应含 forward_only=True 标记")
        self.assertFalse(response.get("reingested"), "响应应显式标 reingested=False")
        self.assertIn("仅", response.get("message", ""), "响应应含'仅新增文档生效'显式提示")
        self.assertIn("不回溯", response.get("message", ""))

        # ③ 绑定确已改为新 profile(仅后续入图按新 schema)。
        self.assertEqual(get_source_schema_profile_id(self.source.id), "customer_profile")

        # ④ 已入文档 metadata 未被改写(既有实体类型快照不变)。
        self.assertEqual(self._doc_metadata(), meta_before, "既有文档 metadata 不得被改写")


class UpdateSourceRouteSchemaProfileTests(unittest.TestCase):
    """P1 · route 层 schema_profile_id 绑定 / 解绑 / 未知 profile 校验（直调 route handler，绕过 FastAPI Depends）。"""

    def setUp(self):
        self.user = UserContext(user_id=f"p1route-{uuid4().hex[:8]}", username="p1route", is_admin=True)
        self.src = _run(create_source(self.user, f"p1route-{uuid4().hex[:8]}", "private"))

    def tearDown(self):
        _delete_source(self.src.id)

    def test_bind_customer_profile_then_get(self):
        # PATCH schema_profile_id=customer_profile → DB 绑定生效。
        _run(update_source_route(self.src.id, UpdateSourceRequest(schema_profile_id="customer_profile"), self.user))
        self.assertEqual(get_source_schema_profile_id(self.src.id), "customer_profile")

    def test_empty_string_clears_profile(self):
        # 先绑定再传空串 → 解绑(get 返回 None)。
        _run(update_source_route(self.src.id, UpdateSourceRequest(schema_profile_id="customer_profile"), self.user))
        _run(update_source_route(self.src.id, UpdateSourceRequest(schema_profile_id=""), self.user))
        self.assertIsNone(get_source_schema_profile_id(self.src.id))

    def test_unknown_profile_raises(self):
        # 未知 profile → set_source_schema_profile 抛 invalid_schema_profile → route raise_http_error。
        with self.assertRaises(Exception):
            _run(update_source_route(self.src.id, UpdateSourceRequest(schema_profile_id="nope"), self.user))

    def test_binding_forgets_cached_lightrag_instance(self):
        # codex P1 审 BLOCK#1 回归:预热 _instances 缓存后 PATCH 绑定 → 缓存必须失效,
        # 否则 get_lightrag 命中旧实例、改绑的 addon_params 对建图不生效。
        lightrag_service._instances[self.src.workspace] = object()  # 模拟该 workspace 已缓存 LightRAG 实例
        _run(update_source_route(self.src.id, UpdateSourceRequest(schema_profile_id="customer_profile"), self.user))
        self.assertNotIn(self.src.workspace, lightrag_service._instances, "绑定后须失效 LightRAG 实例缓存")

    def test_rebind_waits_for_inflight_coldstart_lock(self):
        # codex P1 复审并发竞态:改绑须与 get_lightrag 冷启动共享同一 workspace 锁(互斥),
        # 否则 in-flight 冷启动会在 pop 后把旧 addon_params 实例写回 _instances。
        async def scenario():
            ws = self.src.workspace
            lock = lightrag_service._get_workspace_lock(ws)
            lightrag_service._instances[ws] = object()  # 模拟旧 addon_params 实例
            await lock.acquire()  # 模拟 in-flight 冷启动持有该 workspace 锁
            try:
                task = asyncio.create_task(
                    lightrag_service.set_schema_profile_and_forget(ws, self.src.id, "customer_profile")
                )
                await asyncio.sleep(0.05)
                self.assertFalse(task.done(), "改绑须阻塞等冷启动锁(互斥),不能与冷启动并发")
            finally:
                lock.release()  # 冷启动完成释放锁
            await task
            self.assertNotIn(ws, lightrag_service._instances, "锁释放后改绑应 pop 掉旧实例")
            self.assertEqual(get_source_schema_profile_id(self.src.id), "customer_profile")

        _run(scenario())


if __name__ == "__main__":
    unittest.main()

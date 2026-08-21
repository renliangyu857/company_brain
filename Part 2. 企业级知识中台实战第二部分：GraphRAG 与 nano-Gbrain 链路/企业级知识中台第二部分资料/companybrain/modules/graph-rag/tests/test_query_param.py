"""Feature 011 · GraphRAG 结构化检索 · T4 簇(考卷 specs/011-graphrag-structured-retrieval/acceptance-manifest.md)。

QueryParam 精细化(011 最后一簇):把 009 旋钮/管理员高级配置接线进传给 LightRAG `aquery_data`
的 `QueryParam`。确定性优先——spy/patch LightRAG QueryParam 构造点,**捕获真正传入 aquery_data
的 QueryParam 对象并断其字段值**(非回显、非真跑 LLM)。

- AM-311 top_k/chunk_top_k 接线·可观察非回显:改 limit(取证范围)→ 捕获 QueryParam.top_k 随之变
         (两个不同值各验一次);chunk_top_k 未配 → 派生自 top_k(==top_k,非库默认 20)。
- AM-312 max_total_tokens 可配 → 反映到 QueryParam.max_total_tokens;
         max_entity_tokens/max_relation_tokens **定死取库默认**(011 不覆盖、配置面无此二旋钮)。
- AM-313 enable_rerank 接线(true/false → QueryParam.enable_rerank);未配 rerank 模型 → **告警可观察不静默**。
- AM-314 user_prompt **不在检索端点暴露**(QueryRequest 无 user_prompt 字段;检索路径构造的 QueryParam 未设 user_prompt)。
- AM-315 conversation_history **passthrough 结构**断言(透传进 QueryParam;不传不设不报错);增益不作 AC。

捕获手法:patch `lightrag_service.get_lightrag` 返回 SpyRag,其 `aquery_data` 记录 `param`;
QueryParam 由 lightrag_service 用真 LightRAG `QueryParam` 类构造,故捕获到的是**真正会传入库的对象**。
"""

import asyncio
import inspect
import logging
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

import graph_rag.core.lightrag_service as lightrag_service
import graph_rag.core.search as search_mod
from graph_rag.http.routes.search import QueryRequest

SEARCH_PY = Path(search_mod.__file__)


def _run(coro):
    return asyncio.run(coro)


def _empty_envelope() -> dict:
    """空结构化 envelope——T4 只关心传入的 QueryParam,检索结果内容无关。"""
    return {
        "status": "success",
        "message": "ok",
        "data": {"entities": [], "relationships": [], "chunks": [], "references": []},
        "metadata": {},
    }


class SpyRag:
    """捕获传入 aquery_data 的 QueryParam;rerank_model_func 默认 None(模拟未配 rerank 模型)。"""

    def __init__(self, rerank_model_func=None):
        self.captured_param = None
        self.aquery_data_calls = 0
        self.rerank_model_func = rerank_model_func

    async def aquery_data(self, query, param=None):
        self.aquery_data_calls += 1
        self.captured_param = param
        return _empty_envelope()


def _library_default_query_param():
    """构造一个未被 011 触碰的 LightRAG QueryParam(库默认基线),用于对比 entity/relation token 未被覆盖。"""
    _, QueryParam, _, _, _ = lightrag_service._load_lightrag_symbols()
    return QueryParam()


def _capture_param_via_query_source(*, rerank_model_func=None, **query_source_kwargs):
    """走真 query_source(内部用真 QueryParam 类构造)→ 捕获传入 aquery_data 的 QueryParam。"""
    spy = SpyRag(rerank_model_func=rerank_model_func)

    async def fake_get_lightrag(source):
        return spy

    source = SimpleNamespace(id="src", name="src", kind="private", workspace="ws")
    with mock.patch.object(lightrag_service, "get_lightrag", fake_get_lightrag):
        _run(lightrag_service.query_source(source, "谁向谁汇报", **query_source_kwargs))
    assert spy.aquery_data_calls == 1, "aquery_data 应恰被调用一次"
    return spy.captured_param, spy


class Am311TopKChunkTopKTest(unittest.TestCase):
    """AM-311:top_k/chunk_top_k 接线可观察非回显——改值 → 捕获 QueryParam 字段随之变。"""

    def test_am311_top_k_and_chunk_top_k_wired_observable(self):
        # 设 top_k=N(N 取两个不同值各验一次,值真随配置变、非常量回显):
        param_5, _ = _capture_param_via_query_source(limit=5)
        self.assertEqual(param_5.top_k, 5, "limit=5 → QueryParam.top_k 应为 5(取证范围接线)")

        param_15, _ = _capture_param_via_query_source(limit=15)
        self.assertEqual(param_15.top_k, 15, "limit=15 → QueryParam.top_k 应为 15")

        # 非回显证据:两次构造出的 top_k 确实不同(随 limit 变,不是写死常量)
        self.assertNotEqual(param_5.top_k, param_15.top_k)

        # chunk_top_k 未单独配 → 派生自 top_k(==top_k),而非取库默认(DEFAULT_CHUNK_TOP_K=20)
        self.assertEqual(param_5.chunk_top_k, 5, "chunk_top_k 未配时应派生自 top_k(==5)")
        self.assertEqual(param_15.chunk_top_k, 15, "chunk_top_k 未配时应派生自 top_k(==15)")
        # 佐证:派生值随 top_k 联动,非落到某个固定库默认(5 与 15 不可能同时等于同一常量)
        lib_default = _library_default_query_param()
        self.assertTrue(
            param_5.chunk_top_k != lib_default.chunk_top_k
            or param_15.chunk_top_k != lib_default.chunk_top_k,
            "chunk_top_k 应随 top_k 派生,而非恒等库默认",
        )


class Am312MaxTotalTokensTest(unittest.TestCase):
    """AM-312:max_total_tokens 可配落到 QueryParam;entity/relation token 定死取库默认(配置面无此二旋钮)。"""

    def test_am312_max_total_tokens_configurable_entity_relation_fixed(self):
        lib_default = _library_default_query_param()

        # 配 max_total_tokens=V → 捕获 QueryParam.max_total_tokens==V(可配,反映到库参数)
        V = 12345
        param, _ = _capture_param_via_query_source(limit=10, max_total_tokens=V)
        self.assertEqual(param.max_total_tokens, V, "max_total_tokens 应可配并反映到 QueryParam")
        # 真"可配":V 与库默认不同,证明确被覆盖(非回落库默认)
        self.assertNotEqual(V, lib_default.max_total_tokens)

        # max_entity_tokens / max_relation_tokens **未被 011 覆盖** → 等于库默认(不出现在配置面)
        self.assertEqual(param.max_entity_tokens, lib_default.max_entity_tokens,
                         "max_entity_tokens 应保持库默认(011 不覆盖)")
        self.assertEqual(param.max_relation_tokens, lib_default.max_relation_tokens,
                         "max_relation_tokens 应保持库默认(011 不覆盖)")

        # 配置面(Settings)**无** max_entity_tokens/max_relation_tokens 旋钮(定死取库默认,不暴露)
        from graph_rag.config import Settings
        field_names = set(Settings.model_fields.keys())
        aliases = {f.alias for f in Settings.model_fields.values() if f.alias}
        surface = {n.lower() for n in field_names | aliases}
        self.assertFalse(any("entity_token" in n or "entity_tokens" in n for n in surface),
                         "配置面不应暴露 max_entity_tokens 旋钮")
        self.assertFalse(any("relation_token" in n or "relation_tokens" in n for n in surface),
                         "配置面不应暴露 max_relation_tokens 旋钮")
        # 而 max_total_tokens **是**可配旋钮(存在于配置面)
        self.assertTrue(any("total_tokens" in n for n in surface),
                        "配置面应暴露 max_total_tokens 旋钮(graph_max_total_tokens)")


class Am313EnableRerankTest(unittest.TestCase):
    """AM-313:enable_rerank 接线(true/false → QueryParam.enable_rerank);未配 rerank 模型 → 告警不静默。"""

    def test_am313_enable_rerank_wired_not_silent(self):
        # 配 enable_rerank=True/False → QueryParam.enable_rerank 随之为 True/False
        param_true, _ = _capture_param_via_query_source(limit=10, enable_rerank=True)
        self.assertIs(param_true.enable_rerank, True, "enable_rerank=True 应反映到 QueryParam")

        param_false, _ = _capture_param_via_query_source(limit=10, enable_rerank=False)
        self.assertIs(param_false.enable_rerank, False, "enable_rerank=False 应反映到 QueryParam")

        # 未配 rerank 模型(rerank_model_func=None)且 enable_rerank=True → **告警可观察不静默**:
        with self.assertLogs("graph_rag", level="WARNING") as cm:
            _capture_param_via_query_source(limit=10, enable_rerank=True, rerank_model_func=None)
        joined = "\n".join(cm.output).lower()
        self.assertIn("rerank", joined, "未配 rerank 模型时应发出可观察告警(不静默通过)")

        # 反面:enable_rerank=False 时不应因缺 rerank 模型报无谓告警(不误告警)
        with self.assertLogs("graph_rag", level="WARNING") as cm2:
            logging.getLogger("graph_rag").warning("sentinel")  # 保证 assertLogs 至少有一条不为空
            _capture_param_via_query_source(limit=10, enable_rerank=False, rerank_model_func=None)
        rerank_warns = [line for line in cm2.output if "rerank" in line.lower() and "requested" in line.lower()]
        self.assertEqual(len(rerank_warns), 0, "enable_rerank=False 不应触发缺 rerank 模型告警")


class Am314UserPromptNotExposedTest(unittest.TestCase):
    """AM-314:user_prompt 不在检索端点暴露(QueryRequest 无该字段;检索路径 QueryParam 未设 user_prompt)。"""

    def test_am314_user_prompt_not_exposed_in_retrieval_endpoint(self):
        # QueryRequest 字段含 user_prompt = 0(检索端点不接受 user_prompt 注入,防提示注入 FR-317)
        field_names = set(QueryRequest.model_fields.keys())
        aliases = {f.alias for f in QueryRequest.model_fields.values() if f.alias}
        self.assertNotIn("user_prompt", field_names, "QueryRequest 不应含 user_prompt 字段")
        self.assertFalse(any("user_prompt" in (a or "").lower() for a in aliases),
                         "QueryRequest 不应以 alias 暴露 user_prompt")

        # search() 检索路径构造的 QueryParam 未设 user_prompt(保持库默认 None)
        lib_default = _library_default_query_param()
        self.assertIsNone(lib_default.user_prompt, "前置:LightRAG QueryParam.user_prompt 默认应为 None")
        param, _ = _capture_param_via_query_source(limit=10)
        self.assertIsNone(param.user_prompt, "检索路径构造的 QueryParam 不应设 user_prompt")

        # query_source 签名不接受 user_prompt 入参(检索路径无该注入面)
        sig = inspect.signature(lightrag_service.query_source)
        self.assertNotIn("user_prompt", sig.parameters, "query_source 不应接受 user_prompt 入参")
        # search() 签名亦无 user_prompt 入参
        sig_search = inspect.signature(search_mod.search)
        self.assertNotIn("user_prompt", sig_search.parameters, "search() 不应接受 user_prompt 入参")

        # 检索端点源码(search.py)无 user_prompt 透传/构造(grep 命中 = 0)
        self.assertEqual(SEARCH_PY.read_text(encoding="utf-8").lower().count("user_prompt"), 0,
                         "search.py 检索路径不应出现 user_prompt")


class Am315ConversationHistoryPassthroughTest(unittest.TestCase):
    """AM-315:conversation_history passthrough 结构断言(透传进 QueryParam;不传不设不报错);增益不作 AC。"""

    def test_am315_conversation_history_passthrough_structural(self):
        history = [
            {"role": "user", "content": "谁是华东区总经理"},
            {"role": "assistant", "content": "张伟"},
            {"role": "user", "content": "他向谁汇报"},
        ]

        # 传入 conversation_history=H → 捕获 QueryParam.conversation_history==H(结构 passthrough 成立)
        param, _ = _capture_param_via_query_source(limit=10, conversation_history=history)
        self.assertEqual(param.conversation_history, history,
                         "conversation_history 应结构透传进 QueryParam(passthrough)")

        # 不传时不设该参、不报错(QueryParam.conversation_history 为库默认空结构)
        param_none, _ = _capture_param_via_query_source(limit=10)  # 未传 → 不崩
        self.assertEqual(param_none.conversation_history, [],
                         "不传 conversation_history 时应为库默认空 list,不设不崩")

        # search() 端到端 passthrough:通过 search 传入 → 落到捕获的 QueryParam(端点接受 → 透传)
        captured = {}

        async def fake_query_source(source, query, *, mode="mix", limit=10,
                                    chunk_top_k=None, max_total_tokens=None,
                                    enable_rerank=None, conversation_history=None):
            captured["conversation_history"] = conversation_history
            return _empty_envelope()

        async def fake_list_readable_sources(u):
            return [SimpleNamespace(id="s1", name="s1", kind="private", workspace="w1")]

        with mock.patch.object(search_mod, "query_source", fake_query_source), \
                mock.patch.object(search_mod, "list_readable_sources", fake_list_readable_sources):
            _run(search_mod.search(
                SimpleNamespace(user_id="u", username="u", is_admin=True),
                "他向谁汇报", mode="mix", conversation_history=history,
            ))
        self.assertEqual(captured["conversation_history"], history,
                         "search() 应把 conversation_history 透传给 query_source(端点 passthrough)")


class P22CoreSearchInputPriorityTest(unittest.TestCase):
    """P22-P2:core search/ask 接受 chunk_top_k/max_total_tokens/enable_rerank 入参,且入参优先于 settings。"""

    def test_search_ask_signatures_have_p2_knobs(self):
        for fn_name in ("search", "ask"):
            sig = inspect.signature(getattr(search_mod, fn_name))
            for p in ("chunk_top_k", "max_total_tokens", "enable_rerank"):
                self.assertIn(p, sig.parameters, f"{fn_name}() 应接受 {p} 入参")

    def test_input_overrides_settings_into_query_source(self):
        from types import SimpleNamespace
        from unittest import mock

        captured: dict = {}

        class _FakeSource:
            id = "s1"; name = "s"; kind = "private"; workspace = "ws1"

        async def _fake_query_source(source, query, **kwargs):
            captured.update(kwargs)
            return {"status": "ok", "data": {"entities": [], "relationships": [], "chunks": [], "references": []}, "metadata": {}}

        async def _fake_sources(user):
            return [_FakeSource()]

        class _User:
            user_id = "u1"; username = "u"; is_admin = True

        # codex P2 审#2:settings 设为与入参**不同**的值,证明是"入参覆盖 settings"而非碰巧相等。
        fake_settings = SimpleNamespace(
            query_max_sources=10, query_concurrency=4, query_timeout_seconds=30,
            graph_query_mode="auto",  # auto + 显式 mode → 不触 resolve_mode 网络路由
            graph_chunk_top_k=1, graph_max_total_tokens=2, graph_enable_rerank=False,
        )

        with mock.patch.object(search_mod, "query_source", _fake_query_source), \
             mock.patch.object(search_mod, "list_readable_sources", _fake_sources), \
             mock.patch.object(search_mod, "get_settings", lambda: fake_settings):
            # 入参 99/88/True 覆盖 settings 的 1/2/False。
            _run(search_mod.search(_User(), "谁向谁汇报", limit=10, mode="local",
                                   chunk_top_k=99, max_total_tokens=88, enable_rerank=True))

        self.assertEqual(captured.get("chunk_top_k"), 99, "入参 chunk_top_k=99 应覆盖 settings=1")
        self.assertEqual(captured.get("max_total_tokens"), 88, "入参 max_total_tokens=88 应覆盖 settings=2")
        self.assertEqual(captured.get("enable_rerank"), True, "入参 enable_rerank=True 应覆盖 settings=False")

        # 反向:不传入参 → 落 settings 兜底值(证明兜底路径未破坏)。
        captured.clear()
        with mock.patch.object(search_mod, "query_source", _fake_query_source), \
             mock.patch.object(search_mod, "list_readable_sources", _fake_sources), \
             mock.patch.object(search_mod, "get_settings", lambda: fake_settings):
            _run(search_mod.search(_User(), "谁向谁汇报", limit=10, mode="local"))
        self.assertEqual(captured.get("chunk_top_k"), 1, "不传入参 → 落 settings.graph_chunk_top_k=1")
        self.assertEqual(captured.get("max_total_tokens"), 2, "不传入参 → 落 settings.graph_max_total_tokens=2")
        self.assertEqual(captured.get("enable_rerank"), False, "不传入参 → 落 settings.graph_enable_rerank=False")


if __name__ == "__main__":
    unittest.main()

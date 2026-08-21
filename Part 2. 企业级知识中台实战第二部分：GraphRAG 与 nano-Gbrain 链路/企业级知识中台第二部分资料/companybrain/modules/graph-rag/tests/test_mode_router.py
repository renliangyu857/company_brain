"""Feature 011 · GraphRAG 结构化检索 · T3 簇(考卷 specs/011-graphrag-structured-retrieval/acceptance-manifest.md)。

G-3 心脏:mode 路由器 route_query_mode/resolve_mode——按问题类型路由 local/global/mix,
替换编排层写死 mix;吸收 009 §15 graph_query_mode admin 旋钮。

- AM-307 组合维度·规则金集(确定性,N≥8):关系/邻域→local、格局/主题→global、复合→mix,含边界例,
         逐条断 (mode 正确, mode_source=="rule", matched_rule present),规则先行 100% 主防线(不触网络/LLM)。
- AM-308 组合维度·LLM-GOLDEN:①LLM 兜底黄金集(M≥6,RUN_GRAPH_LLM_TESTS 门控,准确率≥80%,mode_source=="llm");
         ②五 provenance(rule/llm/fallback/admin_fixed/request 各≥1)确定性覆盖(patch classifier);
         ③LLM 超时/失败 → mode=="mix" + mode_source=="fallback"(不崩不空)。
- AM-309 admin_fixed 覆盖路由 + 优先级链(admin_fixed > request > auto 路由)+ 越界 mode → mix。

规则金集确定性(不依赖 LLM/网络);LLM 兜底门控 RUN_GRAPH_LLM_TESTS(慢/非确定,参考 test_documents 门控范式)。
"""

import asyncio
import os
import unittest

from graph_rag.core.mode_router import (
    SUPPORTED_QUERY_MODES,
    classify_by_rules,
    resolve_mode,
    route_query_mode,
)


def _run(coro):
    return asyncio.run(coro)


async def _forbidden_classifier(query):  # noqa: ARG001
    """注入到规则命中路径,证明规则先行短路、绝不触 LLM(确定性主防线)。"""
    raise AssertionError("规则命中路径不得调用 LLM classifier")


# ── AM-307 规则金集(declared N≥14 ≥ 下限 8):(问句, 期望 mode)。含边界例(单字触发词、复合词序)。 ──
RULE_GOLDEN: list[tuple[str, str]] = [
    # 关系/邻域意图 → local
    ("张伟向谁汇报", "local"),
    ("李明的上级是谁", "local"),
    ("公司股东结构", "local"),
    ("上下游供应商情况", "local"),
    ("关联方交易", "local"),          # 边界:单触发词
    ("谁是实际控制人", "local"),      # 边界:单触发词
    # 格局/主题意图 → global
    ("公司整体格局", "global"),
    ("行业分布概览", "global"),
    ("主要业务构成", "global"),
    ("客户排名", "global"),           # 边界:单触发词
    ("市场全貌总览", "global"),
    ("有哪些子公司", "global"),       # 边界:单触发词
    # 复合(两意图皆含)→ mix
    ("整体上下游格局", "mix"),        # 边界:混合词序(local+global)
    ("主要股东汇报关系", "mix"),      # 边界:混合词序(global+local)
]


# ── AM-308 LLM 兜底黄金集(declared M=8 ≥ 下限 6):规则不命中的长尾/口语化问法,(问句, 期望 mode)。 ──
LLM_GOLDEN: list[tuple[str, str]] = [
    ("谁在管着这家公司的日常经营", "local"),
    ("给我讲讲这家公司大体是个什么样子", "global"),
    ("这两家公司平时有生意往来吗", "local"),
    ("把整家公司的全部业务梳理一遍", "global"),
    ("这个人和那个人是什么交情", "local"),
    ("这家企业总的来看规模怎样", "global"),
    ("老板下面直接管哪几个人", "local"),
    ("从宏观层面看这家公司处在什么发展阶段", "global"),
]

LLM_ACCURACY_THRESHOLD = 0.80  # 建议阈值(manifest);真网关略低回报编排者,不静默改。


class ModeRouterRuleGoldenTest(unittest.TestCase):
    """AM-307:规则金集确定性(100% 可钉,规则先行主防线)。"""

    def test_am307_mode_router_rule_golden_deterministic(self):
        # declared N≥8:不坍缩到单 rule 样例。
        self.assertGreaterEqual(len(RULE_GOLDEN), 8, f"规则金集 declared N≥8,实测 {len(RULE_GOLDEN)}")
        # 前置断言:金集本身覆盖 local/global/mix 三类(防单类坍缩)。
        expected_modes = {expected for _, expected in RULE_GOLDEN}
        self.assertEqual(expected_modes, {"local", "global", "mix"}, "金集须覆盖 local/global/mix 三类")

        for query, expected in RULE_GOLDEN:
            with self.subTest(query=query):
                # ① 纯规则函数确定性:mode 正确 + matched_rule 非空。
                rule_mode, matched_rule = classify_by_rules(query)
                self.assertEqual(rule_mode, expected, f"{query!r} 期望 {expected} 实得 {rule_mode}")
                self.assertTrue(matched_rule, f"{query!r} matched_rule 应非空")
                # ② 经 route_query_mode:mode_source=="rule" 且规则短路不触 LLM(注入禁用 classifier)。
                mode, mode_source, rule = _run(
                    route_query_mode(query, classifier=_forbidden_classifier)
                )
                self.assertEqual(mode, expected)
                self.assertEqual(mode_source, "rule")
                self.assertTrue(rule, "matched_rule present")


class ModeRouterLlmFallbackTest(unittest.TestCase):
    """AM-308:LLM 兜底黄金集 + 五 provenance + 超时 fallback。"""

    def test_am308_mode_router_llm_fallback_and_five_provenance(self):
        # ── ② 五 provenance 确定性覆盖(patch classifier,不触真网关)──
        sources_seen: dict[str, str] = {}

        # provenance=rule:规则命中(注入禁用 classifier 证明不触 LLM)。
        m, s, _ = _run(route_query_mode("张伟向谁汇报", classifier=_forbidden_classifier))
        self.assertEqual((m, s), ("local", "rule"))
        sources_seen["rule"] = m

        # provenance=llm:规则不命中 → patched classifier 返回 global → mode_source=="llm"。
        async def _fake_llm_global(query):  # noqa: ARG001
            return "global"

        m, s, _ = _run(route_query_mode("这家公司大体什么样子", classifier=_fake_llm_global))
        self.assertEqual((m, s), ("global", "llm"))
        sources_seen["llm"] = m

        # provenance=fallback(超时):classifier 超时 → mix + fallback(不抛异常)。
        async def _slow(query):  # noqa: ARG001
            await asyncio.sleep(5)
            return "local"

        m, s, _ = _run(route_query_mode("另一句无关键词长尾问法", classifier=_slow, timeout=0.05))
        self.assertEqual(m, "mix")
        self.assertEqual(s, "fallback")
        sources_seen["fallback"] = m

        # provenance=fallback(异常):classifier 抛错 → mix + fallback(降级不崩)。
        async def _boom(query):  # noqa: ARG001
            raise RuntimeError("gateway down")

        m, s, _ = _run(route_query_mode("再来一句无关键词问法", classifier=_boom))
        self.assertEqual((m, s), ("mix", "fallback"))

        # provenance=admin_fixed:009 §15 旋钮钉死,覆盖问题路由。
        m, s, _ = _run(resolve_mode("公司整体格局", request_mode="auto", admin_mode="local"))
        self.assertEqual((m, s), ("local", "admin_fixed"))
        sources_seen["admin_fixed"] = m

        # provenance=request:调用方显式非 auto mode。
        m, s, _ = _run(resolve_mode("公司整体格局", request_mode="global", admin_mode="auto"))
        self.assertEqual((m, s), ("global", "request"))
        sources_seen["request"] = m

        # 五 mode_source 值各命中 ≥1。
        self.assertEqual(
            set(sources_seen) | {"fallback"},
            {"rule", "llm", "fallback", "admin_fixed", "request"},
            f"五 provenance 须各覆盖,实测 {set(sources_seen) | {'fallback'}}",
        )

        # ── ① LLM 兜底黄金集(RUN_GRAPH_LLM_TESTS 门控,真网关,慢/非确定)──
        if os.environ.get("RUN_GRAPH_LLM_TESTS", "1") == "0":
            self.skipTest("RUN_GRAPH_LLM_TESTS=0(跳过慢 LLM 兜底黄金集;确定性部分已覆盖)")
        if not (os.environ.get("AGENT_API_KEY") and os.environ.get("AGENT_BASE_URL") and os.environ.get("AGENT_MODEL")):
            self.skipTest("AGENT_* 网关未配(跳过 LLM 兜底黄金集;确定性部分已覆盖)")

        self.assertGreaterEqual(len(LLM_GOLDEN), 6, f"LLM 金集 declared M≥6,实测 {len(LLM_GOLDEN)}")

        async def _classify_all():
            from graph_rag.core.mode_router import llm_classify_mode
            results = []
            for query, expected in LLM_GOLDEN:
                # 长尾问法必须规则不命中(否则不构成 LLM 兜底测试)。
                rule_mode, _ = classify_by_rules(query)
                self.assertIsNone(rule_mode, f"{query!r} 不应命中规则(应交 LLM 兜底),实得 {rule_mode}")
                # 金集测的是"分类质量",非"网关延迟":给足超时(30s),避免真网关偶发慢响应被
                # 生产热路径的 8s 守卫切成 fallback(那是韧性正确、非路由 bug)。
                mode, mode_source, _ = await route_query_mode(query, timeout=30)
                self.assertEqual(mode_source, "llm", f"{query!r} mode_source 应为 llm,实得 {mode_source}")
                self.assertIn(mode, SUPPORTED_QUERY_MODES)
                results.append((query, expected, mode))
            return results

        results = _run(_classify_all())
        correct = sum(1 for _, expected, mode in results if mode == expected)
        accuracy = correct / len(results)
        wrong = [f"{q!r} 期望 {e} 实得 {m}" for q, e, m in results if m != e]
        self.assertGreaterEqual(
            accuracy,
            LLM_ACCURACY_THRESHOLD,
            f"LLM 兜底准确率 {accuracy:.3f} < {LLM_ACCURACY_THRESHOLD};误判:{wrong}",
        )


class ModeRouterAdminPriorityTest(unittest.TestCase):
    """AM-309:admin_fixed 覆盖路由 + 优先级链 + 越界回退 mix。"""

    def test_am309_admin_fixed_mode_overrides_and_priority(self):
        # ① admin_fixed 覆盖路由:graph_query_mode=local,格局型问句本应路由 global → 被覆盖为 local。
        rule_mode, _ = classify_by_rules("公司整体格局分布")
        self.assertEqual(rule_mode, "global", "前置:该问句规则本应路由 global")
        m, s, _ = _run(resolve_mode("公司整体格局分布", request_mode="auto", admin_mode="local"))
        self.assertEqual(m, "local", "admin_fixed=local 覆盖 global 路由")
        self.assertEqual(s, "admin_fixed")

        # ② 优先级链 admin_fixed > request:admin 存在时 request 显式 mode 不生效。
        m, s, _ = _run(resolve_mode("公司整体格局", request_mode="global", admin_mode="local"))
        self.assertEqual((m, s), ("local", "admin_fixed"), "admin_fixed 优先于 request")

        # ③ 优先级链 request > auto 路由:admin=auto 时 request 显式 mode 优先于问题路由。
        m, s, _ = _run(resolve_mode("公司整体格局", request_mode="local", admin_mode="auto"))
        self.assertEqual((m, s), ("local", "request"), "request 优先于 auto 路由")

        # ④ 两者皆 auto → auto 路由(rule)。
        m, s, _ = _run(
            resolve_mode("张伟向谁汇报", request_mode="auto", admin_mode="auto", classifier=_forbidden_classifier)
        )
        self.assertEqual((m, s), ("local", "rule"))

        # ⑤ 越界 mode 值 → 回退 mix,不崩(SUPPORTED_QUERY_MODES 守卫)。
        m, s, _ = _run(resolve_mode("任意问题", request_mode="banana", admin_mode="auto"))
        self.assertEqual(m, "mix", "越界 request mode → mix")
        m, s, _ = _run(resolve_mode("任意问题", request_mode="auto", admin_mode="weird_mode"))
        self.assertEqual(m, "mix", "越界 admin mode → mix")


if __name__ == "__main__":
    unittest.main()

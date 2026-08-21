import inspect
import unittest

from traditional_rag.core import structured as structured_module
from traditional_rag.core.structured import (
    classify_table_fields,
    apply_structured_filter_plan,
    make_structured_row_payloads,
    plan_structured_filters,
    row_to_semantic_text,
)


class StructuredRetrievalTest(unittest.TestCase):
    def test_classifies_table_fields_for_structured_retrieval(self):
        columns = [
            {"name": "客户名称", "type": "string"},
            {"name": "合同金额", "type": "number"},
            {"name": "区域", "type": "string"},
            {"name": "续约风险", "type": "string"},
        ]

        result = classify_table_fields(columns)

        self.assertEqual(result["text_fields"], ["客户名称", "续约风险"])
        self.assertIn("合同金额", result["numeric_fields"])
        self.assertIn("区域", result["categorical_fields"])

    def test_row_to_semantic_text_keeps_business_meaning_and_metadata(self):
        row = {"客户名称": "赋范科技", "合同金额": 128000, "区域": "华东", "续约风险": "预算冻结"}

        text = row_to_semantic_text(
            row,
            text_fields=["客户名称", "续约风险"],
            metadata_fields=["合同金额", "区域"],
        )

        self.assertIn("客户名称: 赋范科技", text)
        self.assertIn("续约风险: 预算冻结", text)
        self.assertIn("合同金额: 128000", text)
        self.assertIn("区域: 华东", text)

    def test_structured_query_extracts_simple_numeric_and_category_filters(self):
        # 去硬编码后:原领域(区域/合同金额)仍生效——但**经数据派生词表**,非写死常量。
        plan = plan_structured_filters(
            "华东区域合同金额大于100000的续约风险客户",
            columns=["客户名称", "合同金额", "区域", "续约风险"],
            categorical_values={"区域": ["华东", "华南", "华北"]},
        )

        self.assertIn({"column_hint": "区域", "op": "contains", "value": "华东"}, plan["filters"])
        self.assertIn({"column_hint": "合同金额", "op": "gt", "value": 100000}, plan["filters"])

    def test_am406_structured_filter_new_domain_zero_code_change(self):
        # AC-4:换全新领域(科室 + 门诊量,非华东/合同金额)且**不改一行代码**,过滤器仍正确派生。
        columns = ["科室", "门诊量", "主任", "满意度"]
        categorical = {"科室": ["心内科", "呼吸科", "急诊科"]}
        plan = plan_structured_filters(
            "门诊量大于1000的心内科科室", columns=columns, categorical_values=categorical
        )
        # 数值比较:列名来自派生列表(门诊量),非硬编码金额词。
        self.assertIn({"column_hint": "门诊量", "op": "gt", "value": 1000}, plan["filters"])
        # 类别 contains:枚举值来自派生值域(心内科)。
        self.assertIn({"column_hint": "科室", "op": "contains", "value": "心内科"}, plan["filters"])

        # 硬编码域词常量 = 0:planner 源码不再写死华东/合同金额(数据派生的证据)。
        planner_src = inspect.getsource(plan_structured_filters)
        for banned in ("华东", "华北", "华南", "合同金额"):
            self.assertNotIn(banned, planner_src, f"planner 不得硬编码领域词 {banned}")

        # 无法派生出列(空词表)→ 诚实返回空 filters,不静默套用错误列。
        honest = plan_structured_filters("门诊量大于1000", columns=[], categorical_values={})
        self.assertEqual(honest["filters"], [])

    def test_am407_structured_filter_domain_agnostic_multi_domain(self):
        # 组合维度:3 个互异领域各自派生 + 过滤正确(declared N=3,逐域断言,不坍缩到单域)。
        domains = [
            {
                "query": "销售额大于500的华东门店",
                "columns": ["门店", "销售额", "区域"],
                "categorical": {"区域": ["华东", "华西"]},
                "expect_numeric": {"column_hint": "销售额", "op": "gt", "value": 500},
                "expect_category": {"column_hint": "区域", "op": "contains", "value": "华东"},
            },
            {
                "query": "门诊量大于1000的心内科",
                "columns": ["科室", "门诊量"],
                "categorical": {"科室": ["心内科", "急诊科"]},
                "expect_numeric": {"column_hint": "门诊量", "op": "gt", "value": 1000},
                "expect_category": {"column_hint": "科室", "op": "contains", "value": "心内科"},
            },
            {
                "query": "产量小于200的注塑车间",
                "columns": ["车间", "产量"],
                "categorical": {"车间": ["注塑车间", "冲压车间"]},
                "expect_numeric": {"column_hint": "产量", "op": "lt", "value": 200},
                "expect_category": {"column_hint": "车间", "op": "contains", "value": "注塑车间"},
            },
        ]
        self.assertEqual(len(domains), 3)
        for domain in domains:
            plan = plan_structured_filters(
                domain["query"], columns=domain["columns"], categorical_values=domain["categorical"]
            )
            self.assertIn(domain["expect_numeric"], plan["filters"], f"{domain['query']} 数值过滤未派生")
            self.assertIn(domain["expect_category"], plan["filters"], f"{domain['query']} 类别过滤未派生")

        # 全模块级:确认没有任何领域枚举常量被写回 planner(去硬编码的机械兜底)。
        module_src = inspect.getsource(structured_module.plan_structured_filters)
        self.assertNotIn("华东", module_src)

    def test_make_structured_row_payloads_preserves_row_references(self):
        table = {
            "id": "table-1",
            "document_id": "doc-1",
            "source_id": "source-1",
            "columns": [
                {"name": "客户名称", "type": "string"},
                {"name": "合同金额", "type": "number"},
                {"name": "区域", "type": "string"},
                {"name": "续约风险", "type": "string"},
            ],
        }
        rows = [
            {"row_index": 0, "values": {"客户名称": "赋范科技", "合同金额": 128000, "区域": "华东", "续约风险": "预算冻结"}},
        ]

        payloads = make_structured_row_payloads(table, rows)

        self.assertEqual(len(payloads), 1)
        self.assertEqual(payloads[0]["table_id"], "table-1")
        self.assertEqual(payloads[0]["row_index"], 0)
        self.assertIn("客户名称: 赋范科技", payloads[0]["semantic_text"])
        self.assertEqual(payloads[0]["metadata"]["field_plan"]["numeric_fields"], ["合同金额"])

    def test_apply_structured_filter_plan_resolves_column_hints(self):
        values = {"客户名称": "赋范科技", "合同金额": 128000, "区域": "华东", "续约风险": "预算冻结"}
        plan = {
            "filters": [
                {"column_hint": "区域", "op": "contains", "value": "华东"},
                {"column_hint": "合同金额", "op": "gt", "value": 100000},
            ]
        }

        self.assertTrue(apply_structured_filter_plan(values, plan))
        self.assertFalse(apply_structured_filter_plan({**values, "区域": "华南"}, plan))


if __name__ == "__main__":
    unittest.main()

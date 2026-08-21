import { describe, expect, test } from "bun:test";

import { buildScenarioProductSurface, scenarioProductFormLabel } from "./scenario-product-surface";

describe("scenario product surface", () => {
  test("maps official templates to business workbench surfaces instead of a generic chatbot", () => {
    expect(buildScenarioProductSurface("support-agent").kind).toBe("embedded_assistant");
    expect(buildScenarioProductSurface("contract-playbook").kind).toBe("document_review");
    expect(buildScenarioProductSurface("risk-investigation").kind).toBe("graph_explorer");
    expect(buildScenarioProductSurface("customer-360").kind).toBe("report_generator");
    expect(buildScenarioProductSurface("team-handbook").kind).toBe("knowledge_portal");
  });

  test("returns surface-specific actions and prompts for ready scenarios", () => {
    const review = buildScenarioProductSurface("contract-playbook");
    const graph = buildScenarioProductSurface("risk-investigation");
    const support = buildScenarioProductSurface("support-agent");

    expect(review.primaryAction.label).toBe("开始审阅文档");
    expect(review.quickPrompts).toEqual(expect.arrayContaining(["列出高风险条款并给出修改建议。"]));
    expect(graph.primaryAction.label).toBe("打开关系分析");
    expect(graph.contextPanelTitle).toBe("关系与证据");
    expect(support.primaryAction.label).toBe("打开客服代理");
    expect(support.rightRailMode).toBe("widget");
  });

  test("keeps frontstage labels business-readable", () => {
    expect(scenarioProductFormLabel("embedded_assistant")).toBe("嵌入式业务助手");
    expect(scenarioProductFormLabel("document_review")).toBe("文档审阅工作台");
    expect(scenarioProductFormLabel("graph_explorer")).toBe("关系分析工作台");
  });
});

import { describe, expect, test } from "bun:test";

import type { KnowledgeSpaceObject } from "@ff/platform/frontstage";
import {
  buildKnowledgeAssetStats,
  filterKnowledgeAssets,
  knowledgeAssetRiskNote,
  knowledgeGovernanceActions,
  knowledgeModeLabel,
  knowledgeVisibilityLabel
} from "./knowledge-space-view";

const objects: KnowledgeSpaceObject[] = [
  {
    id: "doc-1",
    mode: "document",
    title: "合同审阅证据",
    summary: "合同条款、风险清单和原文引用。",
    sourceLabel: "contract.pdf",
    linkedScenarioId: "scenario-1",
    visibility: "company",
    owner: "法务团队",
    permissionNote: "公司级资料",
    updatedAt: "今天",
    actions: []
  },
  {
    id: "graph-1",
    mode: "relationship",
    title: "客户关系图谱",
    summary: "客户、销售、机会和风险关系。",
    sourceLabel: "crm.csv",
    linkedScenarioId: "scenario-2",
    visibility: "team",
    owner: "销售团队",
    permissionNote: "团队资料",
    updatedAt: "昨天",
    actions: []
  },
  {
    id: "wiki-1",
    mode: "wiki",
    title: "个人销售笔记",
    summary: "私有笔记和复盘。",
    sourceLabel: "notes.md",
    linkedScenarioId: "scenario-3",
    visibility: "private",
    owner: "木羽",
    permissionNote: "个人资料",
    updatedAt: "刚刚",
    actions: []
  }
];

describe("knowledge space view model", () => {
  test("labels RAG-backed asset types and permission scopes in product language", () => {
    expect(knowledgeModeLabel("document")).toBe("文档证据");
    expect(knowledgeModeLabel("relationship")).toBe("关系图谱");
    expect(knowledgeVisibilityLabel("company")).toBe("公司级知识");
  });

  test("builds stats for scopes and asset types", () => {
    expect(buildKnowledgeAssetStats(objects)).toMatchObject({
      total: 3,
      private: 1,
      team: 1,
      company: 1,
      document: 1,
      relationship: 1,
      wiki: 1
    });
  });

  test("filters by scope, asset type and search query", () => {
    expect(filterKnowledgeAssets(objects, { scope: "team", kind: "all", query: "" }).map((object) => object.id)).toEqual(["graph-1"]);
    expect(filterKnowledgeAssets(objects, { scope: "all", kind: "document", query: "合同" }).map((object) => object.id)).toEqual(["doc-1"]);
    expect(filterKnowledgeAssets(objects, { scope: "all", kind: "all", query: "销售" }).map((object) => object.id)).toEqual(["graph-1", "wiki-1"]);
  });

  test("exposes governance actions according to permission boundary", () => {
    expect(knowledgeGovernanceActions(objects[0])).toContain("查看召回范围");
    expect(knowledgeGovernanceActions(objects[1])).toContain("申请公司发布");
    expect(knowledgeGovernanceActions(objects[2])).toContain("申请团队共享");
    expect(knowledgeAssetRiskNote(objects[0])).toContain("全域问答");
  });
});

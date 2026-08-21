import { describe, expect, test } from "bun:test";

import * as store from "./platform-store";
import { JsonAnswerOrchestrator, JsonModuleClient, JsonPlatformStore } from "./json-platform-store";

/**
 * P12 Phase 0 T0.2 契约测试：JSON 适配器行为等价性。
 *
 * 适配器是对现有 platform-store 导出函数的 1:1 字段委托，因此"行为等价"的
 * 最强证明 = 每个适配器方法与原函数是**同一函数引用**（同引用 → 行为必然一致，
 * 无需真跑 DB/HTTP）。任一方法绑错/缺失/多出，本测试即红。
 */

const MODULE_CLIENT_METHODS = [
  "listGraphCurationSources", "getGraphCurationDetail", "mergeGraphCurationEntities",
  "editGraphCurationEntity", "deleteGraphCurationEntity", "deleteGraphCurationRelation",
  "listNaiveDocuments", "getDocumentChunks", "deleteDocumentChunk",
  "listGbrainPageSources", "listGbrainPages", "editGbrainPage",
] as const;

const PLATFORM_STORE_METHODS = [
  "setTraceFeedback", "getMonitoringOverview", "listMonitoringTraces", "getMonitoringTrace",
  "getMonitoringTrends", "getMonitoringFormPanels", "resetPlatformStore", "createStoredScenario",
  "listStoredTasks", "listStoredScenarios", "getStoredScenarioWorkbench", "listStoredKnowledgeObjects",
  "getStoredPlatformSnapshot", "getStoredFilePreview", "listAdminIntakeRequests", "listAdminAuditEvents",
  "updateRuntimeConfig", "updateEngineRetrievalConfig", "getAdminIntegrationSettings",
  "listAdminScenarioTemplates", "createAdminScenarioTemplate", "updateAdminScenarioTemplate",
  "deleteAdminScenarioTemplate", "listAdminKnowledgeAssetDetails", "adminEngineRecallVerify",
  "adminExportKnowledgeAssetsCsv", "adminBatchReviewRequests", "createScenarioDataRequest",
  "getAdminStrategies", "getAdminEvaluations", "getAdminDashboardSnapshot", "listGlobalChatSessions",
  "getGlobalChatSession", "listScenarioChatSessions", "getScenarioChatSession", "decideAdminIntakeRequest",
  "renameGlobalChatSession", "deleteGlobalChatSession",
] as const;

const ANSWER_ORCHESTRATOR_METHODS = [
  "askStoredScenarioKnowledge", "createGlobalChatSession", "appendGlobalChatMessage",
  "createScenarioChatSession", "appendScenarioChatMessage",
] as const;

const storeAny = store as unknown as Record<string, unknown>;

describe("JsonModuleClient 契约", () => {
  const instance = new JsonModuleClient() as unknown as Record<string, unknown>;
  test("绑定 12 个方法", () => expect(MODULE_CLIENT_METHODS).toHaveLength(12));
  test("字段集精确相等（无缺失、无多绑）", () =>
    expect(Object.keys(instance).sort()).toEqual([...MODULE_CLIENT_METHODS].sort()));
  for (const name of MODULE_CLIENT_METHODS) {
    test(`${name} 与原函数同引用`, () => {
      expect(typeof storeAny[name]).toBe("function");
      expect(instance[name]).toBe(storeAny[name]);
    });
  }
});

describe("JsonPlatformStore 契约", () => {
  const instance = new JsonPlatformStore() as unknown as Record<string, unknown>;
  test("绑定 38 个方法", () => expect(PLATFORM_STORE_METHODS).toHaveLength(38));
  test("字段集精确相等（无缺失、无多绑）", () =>
    expect(Object.keys(instance).sort()).toEqual([...PLATFORM_STORE_METHODS].sort()));
  for (const name of PLATFORM_STORE_METHODS) {
    test(`${name} 与原函数同引用`, () => {
      expect(typeof storeAny[name]).toBe("function");
      expect(instance[name]).toBe(storeAny[name]);
    });
  }
});

describe("JsonAnswerOrchestrator 契约", () => {
  const instance = new JsonAnswerOrchestrator() as unknown as Record<string, unknown>;
  test("绑定 5 个方法", () => expect(ANSWER_ORCHESTRATOR_METHODS).toHaveLength(5));
  test("字段集精确相等（无缺失、无多绑）", () =>
    expect(Object.keys(instance).sort()).toEqual([...ANSWER_ORCHESTRATOR_METHODS].sort()));
  for (const name of ANSWER_ORCHESTRATOR_METHODS) {
    test(`${name} 与原函数同引用`, () => {
      expect(typeof storeAny[name]).toBe("function");
      expect(instance[name]).toBe(storeAny[name]);
    });
  }
});

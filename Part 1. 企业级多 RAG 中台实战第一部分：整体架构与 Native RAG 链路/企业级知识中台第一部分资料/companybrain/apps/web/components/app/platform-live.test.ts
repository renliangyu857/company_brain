import { describe, expect, test } from "bun:test";

import {
  computePlatformSnapshotMetrics,
  toKnowledgeSpaceObject,
  toScenarioInstance,
  type LiveKnowledgeRecord,
  type LiveScenarioRecord
} from "./platform-live";

describe("frontstage live platform data mapping", () => {
  test("maps stored scenarios into directly usable scenario cards", () => {
    const scenario: LiveScenarioRecord = {
      id: "scene_real_customer",
      templateId: "customer-360",
      name: "真实客户续约场景",
      description: "基于上传资料生成续约风险和机会分析。",
      visibility: "team",
      ownerName: "木羽",
      status: "ready",
      sourceCount: 3,
      processingGoal: "生成客户续约分析。",
      updatedAt: "2026-06-25T12:00:00.000Z"
    };

    const mapped = toScenarioInstance(scenario);

    expect(mapped.id).toBe("scene_real_customer");
    expect(mapped.owner).toBe("木羽");
    expect(mapped.visibility).toBe("team");
    expect(mapped.status).toBe("ready");
    expect(mapped.readyActions).toEqual(expect.arrayContaining(["直接提问", "查看资料", "生成业务成品"]));
    expect(mapped.recommendedQuestions[0]).toContain("真实客户续约场景");
  });

  test("maps live knowledge records to permission-aware knowledge cards", () => {
    const record: LiveKnowledgeRecord = {
      id: "ko_real_chunk",
      scenarioId: "scene_real_customer",
      title: "真实客户续约场景 · 客户复盘.pdf",
      content: "续约风险来自审批延迟和集成排期。",
      visibility: "company",
      ownerName: "木羽",
      ragEngine: "Naive RAG",
      sourceOriginalName: "客户复盘.pdf",
      createdAt: "2026-06-25T12:00:00.000Z"
    };

    const mapped = toKnowledgeSpaceObject(record);

    expect(mapped.id).toBe("ko_real_chunk");
    expect(mapped.mode).toBe("document");
    expect(mapped.linkedScenarioId).toBe("scene_real_customer");
    expect(mapped.sourceLabel).toBe("客户复盘.pdf");
    expect(mapped.permissionNote).toContain("公司");
    expect(mapped.summary).toContain("续约风险");
  });

  test("computes dashboard metrics from real scenarios tasks and knowledge", () => {
    const metrics = computePlatformSnapshotMetrics({
      scenarios: [
        {
          id: "scene_ready",
          templateId: "customer-360",
          name: "已发布场景",
          description: "",
          visibility: "team",
          ownerName: "木羽",
          status: "ready",
          sourceCount: 1,
          processingGoal: "",
          updatedAt: "2026-06-25T12:00:00.000Z"
        },
        {
          id: "scene_pending",
          templateId: "custom-scenario",
          name: "待处理场景",
          description: "",
          visibility: "private",
          ownerName: "木羽",
          status: "submitted",
          sourceCount: 1,
          processingGoal: "",
          updatedAt: "2026-06-25T12:00:00.000Z"
        }
      ],
      tasks: [
        {
          id: "task_pending",
          scenarioId: "scene_pending",
          title: "处理待处理场景",
          status: "submitted",
          kind: "管理员确认",
          ragMode: "知识百科",
          visibility: "private",
          owner: "木羽",
          submittedAt: "刚刚",
          updatedAt: "刚刚",
          files: ["业务说明.md"],
          waitingFor: "后台管理员",
          progress: 18,
          currentStep: "等待后台配置引擎策略",
          userMessage: "等待后台处理。",
          nextActions: ["等待后台确认"],
          adminEntry: "待管理员确认"
        }
      ],
      knowledge: [
        {
          id: "ko_ready",
          scenarioId: "scene_ready",
          title: "已发布场景 · 资料.md",
          content: "已发布内容",
          visibility: "team",
          ownerName: "木羽",
          ragEngine: "Gbrain",
          sourceOriginalName: "资料.md",
          createdAt: "2026-06-25T12:00:00.000Z"
        }
      ]
    });

    expect(metrics.scenarioCount).toBe(2);
    expect(metrics.readyScenarioCount).toBe(1);
    expect(metrics.pendingTaskCount).toBe(1);
    expect(metrics.readyKnowledgeCount).toBe(1);
  });
});

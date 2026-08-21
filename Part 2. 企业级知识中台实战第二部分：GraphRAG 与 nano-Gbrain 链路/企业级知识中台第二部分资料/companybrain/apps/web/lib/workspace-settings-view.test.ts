import { describe, expect, test } from "bun:test";

import type { PlatformSnapshot } from "../components/app/platform-live";
import { workspaceProfile } from "@ff/platform/frontstage";
import { buildWorkspaceSettingsModel, normalizeWorkspaceRole, roleDisplayName } from "./workspace-settings-view";

const snapshot: PlatformSnapshot = {
  scenarios: [
    { id: "s1", templateId: "t1", name: "客户简报", description: "", visibility: "team", ownerName: "木羽", status: "ready", sourceCount: 2, processingGoal: "", updatedAt: new Date().toISOString() }
  ],
  tasks: [
    { id: "task-1", scenarioId: "s1", title: "资料入库", status: "submitted", kind: "管理员确认", ragMode: "文档证据", visibility: "team", owner: "木羽", submittedAt: "刚刚", updatedAt: "刚刚", files: [], waitingFor: "后台管理员", progress: 15, currentStep: "等待确认", userMessage: "", nextActions: [], adminEntry: "" }
  ],
  knowledge: [
    { id: "k1", scenarioId: "s1", title: "合同证据", content: "制度", visibility: "company", ownerName: "法务", ragEngine: "Naive RAG", sourceOriginalName: "policy.pdf", createdAt: new Date().toISOString() },
    { id: "k2", scenarioId: "s1", title: "销售图谱", content: "关系", visibility: "team", ownerName: "销售", ragEngine: "GraphRAG", sourceOriginalName: "crm.csv", createdAt: new Date().toISOString() }
  ]
};

describe("workspace settings view model", () => {
  test("normalizes roles for frontstage workspace settings", () => {
    expect(normalizeWorkspaceRole("admin")).toBe("admin");
    expect(normalizeWorkspaceRole("unknown")).toBe("member");
    expect(roleDisplayName("owner")).toBe("空间所有者");
  });

  test("builds settings rows from real snapshot counts", () => {
    const model = buildWorkspaceSettingsModel({ profile: workspaceProfile, role: "member", snapshot });
    expect(model.identityRows.find((row) => row.label === "当前身份")?.value).toBe("业务成员");
    expect(model.permissionRows.find((row) => row.label === "公司知识")?.value).toContain("1 个资产");
    expect(model.auditRows.find((row) => row.label === "待处理任务")?.status).toBe("建议复核");
    expect(model.connectorRows.map((row) => row.label)).toContain("模型与解析服务");
  });
});

import { describe, expect, test } from "bun:test";
import { buildDemoScenarioSeedRequests } from "./demo-data";
import {
  createScenario,
  listKnowledgeObjects,
  listProcessingTasks,
  listScenarioInstances,
  processProcessingTask,
  resetPlatformState
} from "./scenarios";

const user = { userId: "user-1", username: "张磊", isAdmin: false };

describe("scenario lifecycle", () => {
  test("creates a scenario and first processing task from a template", async () => {
    resetPlatformState();
    const result = await createScenario(user, {
      templateId: "personal-wiki",
      name: "张磊销售笔记 Wiki",
      visibility: "private",
      uploadedFiles: [{ name: "客户复盘.md", text: "客户复盘资料" }]
    });

    expect(result.instance.templateId).toBe("personal-wiki");
    expect(result.instance.status).toBe("submitted");
    expect(result.task.scenarioId).toBe(result.instance.id);
    expect(result.task.status).toBe("submitted");
    expect(listScenarioInstances(user)).toHaveLength(1);
  });

  test("processing task creates a ready knowledge projection", async () => {
    resetPlatformState();
    const request = buildDemoScenarioSeedRequests().find((item) => item.template_id === "customer-360")!;
    const created = await createScenario(user, {
      templateId: request.template_id,
      name: request.name,
      description: request.description,
      visibility: request.visibility,
      uploadedFiles: request.uploaded_files,
      businessOptions: request.business_options
    });

    const processed = await processProcessingTask(created.task.id);
    const tasks = listProcessingTasks(user);
    const objects = listKnowledgeObjects(user);

    expect(processed.status).toBe("ready");
    expect(tasks[0].status).toBe("ready");
    expect(objects).toHaveLength(1);
    expect(objects[0].mode).toBe("relationship");
    expect(objects[0].citations.length).toBeGreaterThanOrEqual(2);
  });

  test("bulk seed requests can create at least thirty ready scenarios", async () => {
    resetPlatformState();
    for (const request of buildDemoScenarioSeedRequests()) {
      const created = await createScenario(user, {
        templateId: request.template_id,
        name: request.name,
        description: request.description,
        visibility: request.visibility,
        uploadedFiles: request.uploaded_files,
        businessOptions: request.business_options
      });
      await processProcessingTask(created.task.id);
    }

    expect(listScenarioInstances(user).length).toBeGreaterThanOrEqual(30);
    expect(listProcessingTasks(user).every((task) => task.status === "ready")).toBe(true);
    expect(listKnowledgeObjects(user).length).toBeGreaterThanOrEqual(30);
  });

  test("filters scenario and knowledge access by team and organization", async () => {
    resetPlatformState();
    const salesOwner = { userId: "sales-owner", username: "销售负责人", isAdmin: false, organizationId: "org-main", teamIds: ["sales"] };
    const salesPeer = { userId: "sales-peer", username: "销售同事", isAdmin: false, organizationId: "org-main", teamIds: ["sales"] };
    const legalPeer = { userId: "legal-peer", username: "法务同事", isAdmin: false, organizationId: "org-main", teamIds: ["legal"] };
    const outsideOrg = { userId: "outside", username: "外部组织", isAdmin: false, organizationId: "org-other", teamIds: ["sales"] };

    const teamScenario = await createScenario(salesOwner, {
      templateId: "customer-360",
      name: "销售团队客户画像",
      visibility: "team",
      uploadedFiles: [{ name: "客户资料.md", text: "销售资料" }]
    });
    const companyScenario = await createScenario(salesOwner, {
      templateId: "policy-evidence",
      name: "公司制度问答",
      visibility: "company",
      uploadedFiles: [{ name: "制度.md", text: "公司制度" }]
    });
    await processProcessingTask(teamScenario.task.id);
    await processProcessingTask(companyScenario.task.id);

    expect(listScenarioInstances(salesPeer).map((item) => item.id)).toEqual(expect.arrayContaining([teamScenario.instance.id, companyScenario.instance.id]));
    expect(listScenarioInstances(legalPeer).map((item) => item.id)).not.toContain(teamScenario.instance.id);
    expect(listScenarioInstances(legalPeer).map((item) => item.id)).toContain(companyScenario.instance.id);
    expect(listKnowledgeObjects(outsideOrg)).toHaveLength(0);
    expect(listKnowledgeObjects(salesPeer).find((item) => item.scenarioId === teamScenario.instance.id)?.accessControl).toMatchObject({
      scope: "team",
      organizationId: "org-main",
      teamIds: ["sales"]
    });
  });

  test("keeps unassigned team scenarios private to owner and admins", async () => {
    resetPlatformState();
    const owner = { userId: "owner", username: "负责人", isAdmin: false, organizationId: "org-main" };
    const peerWithoutTeam = { userId: "peer", username: "同组织成员", isAdmin: false, organizationId: "org-main" };

    const created = await createScenario(owner, {
      templateId: "team-handbook",
      name: "未分配团队手册",
      visibility: "team",
      uploadedFiles: [{ name: "手册.md", text: "团队资料" }]
    });
    await processProcessingTask(created.task.id);

    expect(listKnowledgeObjects(owner)).toHaveLength(1);
    expect(listKnowledgeObjects(peerWithoutTeam)).toHaveLength(0);
  });
});

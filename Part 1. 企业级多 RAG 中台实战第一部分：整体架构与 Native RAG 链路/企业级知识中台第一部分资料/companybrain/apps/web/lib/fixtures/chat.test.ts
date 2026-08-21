import { describe, expect, test } from "bun:test";
import { answerFor, taskForAction } from "./chat";

describe("chat-first task actions", () => {
  test("relation answers expose a business task action", () => {
    const answer = answerFor("赋范科技值不值得续约？");

    expect(answer.actions?.map((item) => item.label)).toContain("生成续约风险简报");
    expect(answer.actions?.[0].taskId).toBe("renewal-brief");
  });

  test("task canvas has ordered steps and a reusable artifact", () => {
    const task = taskForAction("renewal-brief");

    expect(task?.title).toBe("续约风险简报");
    expect(task?.steps.map((step) => step.title)).toEqual(["确认对象", "收集证据", "生成草稿", "保存成品"]);
    expect(task?.artifact.title).toContain("赋范科技");
  });
});

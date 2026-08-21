import { describe, expect, test } from "bun:test";
import { readFileSync } from "node:fs";

const checkedFiles = [
  "app/page.tsx",
  "components/site/site-header.tsx",
  "components/site/site-footer.tsx",
  "components/app/platform.tsx",
  "components/admin/admin-pages.tsx"
];

describe("navigation policy", () => {
  test("keeps first-party navigation in the current browser tab", () => {
    const source = checkedFiles.map((file) => readFileSync(`apps/web/${file}`, "utf8")).join("\n");

    expect(source).not.toContain('target="_blank"');
    expect(source).not.toContain("window.open");
  });

  test("homepage footer points at existing frontstage routes", () => {
    const footer = readFileSync("apps/web/components/site/site-footer.tsx", "utf8");

    expect(footer).toContain('href="/app"');
    expect(footer).toContain('href="/app/knowledge"');
    expect(footer).toContain('href="/app/settings"');
    expect(footer).not.toContain('href="/app/browse"');
    expect(footer).not.toContain('href="/app/me"');
  });

  test("homepage uses professional entry labels and no demo-data framing", () => {
    const header = readFileSync("apps/web/components/site/site-header.tsx", "utf8");
    const page = readFileSync("apps/web/app/page.tsx", "utf8");
    const heroAnswer = readFileSync("apps/web/components/site/hero-answer.tsx", "utf8");
    const scenarioRows = readFileSync("apps/web/components/site/scenario-rows.tsx", "utf8");

    expect(header.indexOf("知识应用工作台")).toBeLessThan(header.indexOf("知识运营后台"));
    expect(header.lastIndexOf("ThemeToggle")).toBeGreaterThan(header.indexOf("知识运营后台"));
    expect(page).not.toContain("教学数据");
    expect(heroAnswer).not.toContain("实时教学");
    expect(page).not.toContain("进入前台 · 问公司大脑");
    expect(page).not.toContain("进入后台 · 管理知识库");
    expect(page).toContain("把公司知识沉淀为");
    expect(page).toContain("知识应用工作台");
    expect(page).toContain("知识运营后台");
    expect(scenarioRows).toContain("关系图谱知识库 · 客户 / 风控 / 尽调");
    expect(scenarioRows).toContain("业务关系网");
  });

  test("frontstage account controls are grouped into an account menu", () => {
    const platform = readFileSync("apps/web/components/app/platform.tsx", "utf8");

    expect(platform).toContain("ux-account-menu");
    expect(platform).toContain("权限范围");
    expect(platform).toContain("退出登录");
    expect(platform).toContain("handleLogout");
    expect(platform).not.toContain('className="ux-logout"');
  });

  test("frontstage home summary entries remain clickable and permission-aware", () => {
    const platform = readFileSync("apps/web/components/app/platform.tsx", "utf8");

    expect(platform).toContain('<KpiCard href="/app/scenarios"');
    expect(platform).toContain('<KpiCard href="/app/knowledge"');
    expect(platform).toContain('<KpiCard href="/app/tasks"');
    expect(platform).toContain('<KpiCard href="/app/templates"');
    expect(platform).toContain("home-scenario-row");
    expect(platform).toContain("home-task-row");
    expect(platform).toContain("home-scope-badge scope-${scenario.visibility}");
    expect(platform).toContain("home-scope-badge scope-${task.visibility}");
    expect(platform).toContain("href={`/app/scenarios/${scenario.id}`}");
    expect(platform).toContain("href={`/app/scenarios/${task.scenarioId}/tasks`}");
  });

  test("frontstage sidebar uses product-specific navigation labels", () => {
    const fixtures = readFileSync("packages/platform/src/frontstage.ts", "utf8");
    const platform = readFileSync("apps/web/components/app/platform.tsx", "utf8");
    const workspaceNavBlock = fixtures.slice(
      fixtures.indexOf("export const workspaceNav"),
      fixtures.indexOf("export const scenarioLifecycle")
    );

    ["应用总览", "全域问答", "方案模板", "业务场景", "处理任务", "知识资产", "空间设置"].forEach((label) => {
      expect(workspaceNavBlock).toContain(label);
    });
    expect(platform).toContain('title="应用总览"');
    expect(platform).toContain('title="全域问答"');
    expect(platform).toContain('title="知识资产"');
    expect(workspaceNavBlock).not.toContain('label: "工作台"');
    expect(workspaceNavBlock).not.toContain('label: "场景"');
    expect(workspaceNavBlock).not.toContain('label: "任务"');
    expect(workspaceNavBlock).not.toContain('label: "知识"');
    expect(workspaceNavBlock).not.toContain('label: "设置"');
  });

  test("global ask is a professional mixed-retrieval workspace", () => {
    const platform = readFileSync("apps/web/components/app/platform.tsx", "utf8");

    expect(platform).toContain("global-ask-workspace");
    expect(platform).toContain("global-chat-history");
    expect(platform).toContain("global-chat-thread");
    expect(platform).toContain("global-source-rail");
    expect(platform).toContain("/api/platform/chat-sessions");
    expect(platform).toContain("先提出一个业务问题，再让公司大脑组织证据。");
    expect(platform).toContain("recentGlobalEntries");
    expect(platform).toContain("最近使用");
    expect(platform).toContain("当前知识范围");
    expect(platform).toContain("文档证据");
    expect(platform).toContain("关系图谱");
    expect(platform).toContain("知识百科");
    expect(platform).toContain("回答范围");
    expect(platform).toContain("连续追问");
    expect(platform).toContain("global-answer-scope-list");
    expect(platform).toContain("上传资料");
    expect(platform).toContain('accept=".pdf,.doc,.docx,.md,.csv,.xlsx,.json,image/*,audio/*,video/*"');
    expect(platform).toContain("推荐沉淀");
    expect(platform).toContain("routeReason");
    expect(platform).toContain("global-inline-references");
    expect(platform).toContain("global-followup-templates");
    expect(platform).toContain("global-source-section");
    expect(platform).toContain("recommendedTemplates");
    expect(platform).not.toContain('className="global-retrieval-strip"');
    expect(platform).not.toContain("附件分析");
    expect(platform).not.toContain("上下文管理");
    expect(platform).not.toContain("长期记忆");
  });

  test("home ask entry accepts attachments before routing to global ask", () => {
    const platform = readFileSync("apps/web/components/app/platform.tsx", "utf8");

    expect(platform).toContain("home-ask-attachments");
    expect(platform).toContain("支持 PDF、Word、Markdown、表格、图片、音频和视频");
    expect(platform).toContain("home-attachment-list");
    expect(platform).toContain("setHomeAttachments");
    expect(platform).toContain('router.push(`/app/ask?q=${encodeURIComponent(q)}`)');
    expect(platform).toContain('accept=".pdf,.doc,.docx,.md,.csv,.xlsx,.json,image/*,audio/*,video/*"');
  });

  test("home ask exposes context controls instead of ambiguous prompt shortcut buttons", () => {
    const platform = readFileSync("apps/web/components/app/platform.tsx", "utf8");

    expect(platform).toContain("home-context-tools");
    expect(platform).toContain("上传资料");
    expect(platform).toContain("知识范围");
    expect(platform).toContain("输出形式");
    expect(platform).toContain("全公司知识");
    expect(platform).toContain("直接回答");
    expect(platform).not.toContain('setQuestion("生成一份华东区客户续约风险报告")');
    expect(platform).not.toContain('setQuestion("追问赋范科技续约风险的来源依据")');
    expect(platform).not.toContain('setQuestion("分析这批客户资料里的潜在机会")');
  });
});

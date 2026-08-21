import { describe, expect, test } from "bun:test";
import type { ReactNode } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { AdminAuditPage, AdminEvaluationsPage, AdminGraphPage, AdminKnowledgeBasesPage, AdminKnowledgeEnginePage, AdminOverviewPage, AdminPipelinesPage, AdminStrategiesPage, AdminTemplatesPage } from "./admin-pages";
import { AdminSettingsPage } from "./admin-settings-page";
import { AuthProvider } from "../../lib/auth-context";
import { ThemeProvider } from "../theme-provider";
import { adminIntegrationSettings, adminIntakeRequests } from "../../lib/fixtures/admin-governance";

function renderAdminPage(element: ReactNode) {
  return renderToStaticMarkup(
    <ThemeProvider>
      <AuthProvider>
        {element}
      </AuthProvider>
    </ThemeProvider>,
  );
}

const sampleAsset = {
  id: "asset-naive-chunk",
  kind: "chunk",
  engine: "Naive RAG" as const,
  title: "文档切片 · 张磊销售笔记.md",
  metric: "约 120 字",
  status: "已切片",
  sourceOriginalName: "张磊销售笔记.md",
  scenarioName: "张磊销售笔记知识库",
  visibilityLabel: "个人",
  ownerName: "木羽",
  createdAt: "2026-06-25T12:00:00.000Z",
  content: "客户预算周期、续约风险和上线阻塞。",
  metadata: [
    { label: "来源文件", value: "张磊销售笔记.md" },
    { label: "业务场景", value: "张磊销售笔记知识库" },
    { label: "权限范围", value: "个人 · 木羽" },
    { label: "知识对象", value: "ko_sales_notes" }
  ]
};

const graphAsset = {
  ...sampleAsset,
  id: "asset-graph-entity",
  kind: "entity",
  engine: "GraphRAG" as const,
  title: "实体表 · 赋范科技客户画像",
  metric: "12 个实体",
  status: "已抽取",
  sourceOriginalName: "客户关系.pdf",
  scenarioName: "赋范科技客户画像",
  content: "客户、合同、风险信号和关键干系人实体。",
  metadata: [
    { label: "来源文件", value: "客户关系.pdf" },
    { label: "业务场景", value: "赋范科技客户画像" },
    { label: "权限范围", value: "团队 · sales" },
    { label: "知识对象", value: "ko_graph" }
  ]
};

const gbrainAsset = {
  ...sampleAsset,
  id: "asset-gbrain-wiki",
  kind: "wiki",
  engine: "Gbrain" as const,
  title: "知识页 · 入职手册",
  metric: "1 页",
  status: "已发布",
  sourceOriginalName: "入职手册.md",
  scenarioName: "销售新人入职手册",
  content: "新人入职流程、常见问题和制度说明。",
  metadata: [
    { label: "来源文件", value: "入职手册.md" },
    { label: "业务场景", value: "销售新人入职手册" },
    { label: "权限范围", value: "团队 · sales" },
    { label: "知识对象", value: "ko_gbrain" }
  ]
};

const dashboardSnapshot = {
  requests: { total: 3, pending: 1, processing: 1, published: 1, rejected: 0 },
  assets: { total: 12, gbrain: 4, naive: 5, graph: 3 },
  healthCards: [
    { id: "platform-store" as const, label: "平台状态库", value: "可用", detail: "3 个资料请求，12 条资产记录", status: "healthy" as const, route: "/admin/pipelines" },
    { id: "Gbrain" as const, label: "Gbrain", value: "可用", detail: "nano-brain 服务可用", status: "healthy" as const, route: "/admin/knowledge-bases/gbrain" },
    { id: "Naive RAG" as const, label: "Naive RAG", value: "可用", detail: "traditional-rag 服务可用", status: "healthy" as const, route: "/admin/knowledge-bases/naive" },
    { id: "GraphRAG" as const, label: "GraphRAG", value: "需复核", detail: "LightRAG 服务需要复核", status: "degraded" as const, route: "/admin/knowledge-bases/graph" }
  ],
  dataOverview: [
    { scope: "个人" as const, total: 2, unit: "条资产", module: "个人知识空间", owner: "创建者", policy: "仅创建者和管理员可读", health: "healthy" as const },
    { scope: "团队" as const, total: 6, unit: "条资产", module: "团队知识空间", owner: "团队负责人", policy: "仅同团队成员可读", health: "healthy" as const },
    { scope: "公司" as const, total: 4, unit: "条资产", module: "公司大脑", owner: "管理员", policy: "发布后可被全局问答召回", health: "healthy" as const }
  ]
};

describe("admin dashboard page", () => {
  test("renders dashboard from real platform snapshot instead of static fixture health", () => {
    const html = renderAdminPage(<AdminOverviewPage initialRequests={[adminIntakeRequests[0]]} dashboard={dashboardSnapshot} />);

    expect(html).toContain("系统健康、知识资产和待办一屏总览");
    expect(html).toContain("平台状态库");
    expect(html).toContain("3 个资料请求，12 条资产记录");
    expect(html).toContain("GraphRAG");
    expect(html).toContain("LightRAG 服务需要复核");
    expect(html).toContain("待处理资料包");
    expect(html).toContain("知识库资产");
    expect(html).toContain("团队知识空间");
  });
});

describe("admin knowledge base page", () => {
  test("shows a full knowledge asset management console instead of asset cards only", () => {
    const html = renderAdminPage(<AdminKnowledgeBasesPage initialAssets={[sampleAsset, graphAsset, gbrainAsset]} />);

    expect(html).toContain("知识资产管理台");
    expect(html).toContain("资产总览");
    expect(html).toContain("资产清单");
    expect(html).toContain("详情检查器");
    expect(html).toContain("引擎治理");
    expect(html).toContain("Naive RAG 治理");
    expect(html).toContain("GraphRAG 治理");
    expect(html).toContain("Gbrain 治理");
    expect(html).toContain("张磊销售笔记知识库");
    expect(html).toContain("文档切片 · 张磊销售笔记.md");
    expect(html).toContain("权限范围");
    expect(html).toContain("召回验证");
    expect(html).toContain('aria-label="知识库资产二级导航"');
    expect(html).toContain("资产总览");
    expect(html).toContain("Gbrain 管理");
    expect(html).toContain("Naive RAG 管理");
    expect(html).toContain("GraphRAG 管理");
    expect(html).toContain('data-asset-row="asset-naive-chunk"');
    expect(html).toContain('href="/admin/knowledge-bases/naive"');
    expect(html).toContain('href="/admin/knowledge-bases/graph"');
    expect(html).toContain('href="/admin/knowledge-bases/gbrain"');
  });

  test("shows dedicated Naive RAG management page with chunk and vector operations", () => {
    const html = renderAdminPage(<AdminKnowledgeEnginePage engine="Naive RAG" initialAssets={[sampleAsset]} />);

    expect(html).toContain("Naive RAG 资产管理");
    expect(html).toContain("专业工具栏");
    expect(html).toContain("文档库工作台");
    expect(html).toContain("切片队列");
    expect(html).toContain("向量记录");
    expect(html).toContain("元数据过滤");
    expect(html).toContain("召回调试");
    expect(html).toContain("Chunk 浏览器");
    expect(html).toContain("TopK 召回实验");
    expect(html).toContain("向量索引批次");
    expect(html).toContain('data-chunk-row="asset-naive-chunk"');
    expect(html).toContain("文档与切片");
    expect(html).toContain("向量索引");
    expect(html).toContain("引用证据");
    expect(html).toContain("召回验证");
    expect(html).toContain("文档切片 · 张磊销售笔记.md");
    expect(html).toContain('data-engine-row="asset-naive-chunk"');
    expect(html).toContain('class="admin-subnav-link active" aria-current="page" href="/admin/knowledge-bases/naive"');
  });

  test("shows dedicated GraphRAG management page with graph-specific governance", () => {
    const html = renderAdminPage(<AdminKnowledgeEnginePage engine="GraphRAG" initialAssets={[graphAsset]} />);

    expect(html).toContain("GraphRAG 资产管理");
    expect(html).toContain("专业工具栏");
    expect(html).toContain("图谱工作台");
    expect(html).toContain("实体目录");
    expect(html).toContain("关系复核");
    expect(html).toContain("社区摘要");
    expect(html).toContain("路径查询");
    expect(html).toContain("图谱画布");
    expect(html).toContain("关系边表");
    expect(html).toContain("低置信复核队列");
    expect(html).toContain("多跳路径查询");
    expect(html).toContain('data-graph-node="赋范科技客户画像"');
    expect(html).toContain("实体表");
    expect(html).toContain("关系边");
    expect(html).toContain("图谱画布");
    expect(html).toContain("复核队列");
    expect(html).toContain("赋范科技客户画像");
  });

  test("shows dedicated Gbrain management page with wiki-specific governance", () => {
    const html = renderAdminPage(<AdminKnowledgeEnginePage engine="Gbrain" initialAssets={[gbrainAsset]} />);

    expect(html).toContain("Gbrain 资产管理");
    expect(html).toContain("专业工具栏");
    expect(html).toContain("知识大脑工作台");
    expect(html).toContain("页面目录");
    expect(html).toContain("事实记忆");
    expect(html).toContain("主题互链");
    expect(html).toContain("权限发布");
    expect(html).toContain("页面树");
    expect(html).toContain("事实卡治理");
    expect(html).toContain("来源映射");
    expect(html).toContain('data-wiki-page="asset-gbrain-wiki"');
    expect(html).toContain("知识页");
    expect(html).toContain("事实卡");
    expect(html).toContain("目录互链");
    expect(html).toContain("来源目录");
    expect(html).toContain("销售新人入职手册");
  });
});

describe("admin template governance page", () => {
  test("renders template governance as an admin operation console with permissions and destructive action boundaries", () => {
    const html = renderAdminPage(<AdminTemplatesPage initialTemplates={[
      {
        id: "customer-360",
        name: "客户 360 简报",
        category: "销售",
        state: "official",
        source: "official",
        owner: "平台运营",
        headline: "输入客户名，生成会前客户简报、风险信号、机会信号和下一步建议。",
        acceptedFiles: ["表格资料", "关系数据", "文档资料"],
        inputExamples: ["客户档案", "会议记录", "合同"],
        outputCapabilities: ["客户简报", "关系线索", "行动建议"],
        productForm: ["report_generator", "graph_explorer", "hybrid"],
        reviewRequirement: "建议管理员确认",
        evidenceSources: ["_research/official-template-best-practice-research.md", "https://ragflow.io/"],
        evidenceCoverage: 92,
        demoReadiness: 90,
        canEdit: true,
        canDelete: false,
        createdAt: "2026-06-25T00:00:00.000Z",
        updatedAt: "2026-06-25T00:00:00.000Z"
      },
      {
        id: "template-custom-service-quality",
        name: "售后质检分析",
        category: "客服",
        state: "candidate",
        source: "custom",
        owner: "知识运营",
        headline: "分析客服录音、工单和质检表，输出服务风险与改进建议。",
        acceptedFiles: ["音频", "表格资料", "文档资料"],
        inputExamples: ["客服录音", "工单导出", "质检表"],
        outputCapabilities: ["质检摘要", "风险清单", "改进建议"],
        productForm: ["report_generator", "task_workflow"],
        reviewRequirement: "需要管理员确认",
        evidenceSources: ["内部模板评审"],
        evidenceCoverage: 66,
        demoReadiness: 45,
        canEdit: true,
        canDelete: true,
        createdAt: "2026-06-25T00:00:00.000Z",
        updatedAt: "2026-06-25T00:00:00.000Z"
      }
    ]} />);

    expect(html).toContain("模板权限与发布治理");
    expect(html).toContain("新建模板");
    expect(html).toContain("官方内置");
    expect(html).toContain("自定义模板");
    expect(html).toContain("官方不可删");
    expect(html).toContain("删除");
    expect(html).toContain("表格资料 / 关系数据 / 文档资料");
    expect(html).toContain("音频 / 表格资料 / 文档资料");
    expect(html).toContain("发布门禁");
    expect(html).toContain("处理能力");
  });
});

describe("admin pipeline page", () => {
  test("keeps engine parameters collapsed until an engine is selected", () => {
    const html = renderAdminPage(<AdminPipelinesPage initialRequests={[adminIntakeRequests[0]]} />);

    expect(html).toContain("选择一个入库引擎后展开参数");
    expect(html).not.toContain("入库进度");
    expect(html).not.toContain("可配置参数");
  });

  test("shows generated assets for a published request", () => {
    const publishedRequest = {
      ...adminIntakeRequests[0],
      status: "已发布" as const,
      selectedEngine: "GraphRAG" as const,
      actions: ["查看资料"]
    };
    const html = renderAdminPage(<AdminPipelinesPage initialRequests={[publishedRequest]} />);

    expect(html).toContain("GraphRAG 已生成的可查看资产");
    expect(html).toContain("知识图谱");
    expect(html).toContain("实体表");
    expect(html).toContain("关系边");
    expect(html).toContain('data-asset-kind="graph"');
  });

  test("shows uploaded file access scope in the admin intake workbench", () => {
    const request = {
      ...adminIntakeRequests[0],
      visibility: "团队" as const,
      storedFiles: [
        {
          id: "file-team",
          originalName: "客户资料.md",
          relativePath: "uploads/team/customer.md",
          size: 42,
          accessControl: { scope: "team" as const, organizationId: "org-main", teamIds: ["sales"] },
          originalState: "temporary" as const,
          originalAvailable: true,
          retentionPolicy: "retain_source" as const,
          retentionReason: "Markdown 是可读、可版本化的知识源，入库后继续保留。"
        }
      ]
    };
    const html = renderAdminPage(<AdminPipelinesPage initialRequests={[request]} />);

    expect(html).toContain("权限：团队 · sales");
  });
});

describe("admin governance modules", () => {
  test("renders retrieval strategies as an operational matrix with parameter and rollout controls", () => {
    const html = renderAdminPage(<AdminStrategiesPage />);

    expect(html).toContain("策略矩阵");
    expect(html).toContain("参数面板");
    expect(html).toContain("发布绑定");
    expect(html).toContain("回归验证");
    expect(html).toContain('data-strategy-id="traditional-evidence-first"');
    expect(html).toContain("Evidence-first Retrieval");
  });

  test("renders graph governance as a graph operations console rather than a simple canvas", () => {
    const html = renderAdminPage(<AdminGraphPage />);

    expect(html).toContain("图谱运营台");
    expect(html).toContain("实体目录");
    expect(html).toContain("关系边台账");
    expect(html).toContain("低置信队列");
    expect(html).toContain("路径探查");
    expect(html).toContain('data-graph-detail-node="ff"');
  });

  test("renders quality evaluations with datasets, comparisons, evidence coverage and failure review", () => {
    const html = renderAdminPage(<AdminEvaluationsPage />);

    expect(html).toContain("评测任务台");
    expect(html).toContain("问题集");
    expect(html).toContain("策略对比");
    expect(html).toContain("证据覆盖");
    expect(html).toContain("失败案例复盘");
  });

  test("renders audit logs with filters and risk-oriented traceability", () => {
    const html = renderAdminPage(<AdminAuditPage />);

    expect(html).toContain("审计过滤器");
    expect(html).toContain("变更流水");
    expect(html).toContain("风险动作");
    expect(html).toContain("可追溯影响");
  });

  test("renders system integrations as a service operations cockpit", () => {
    const html = renderAdminPage(<AdminSettingsPage initialSettings={adminIntegrationSettings} />);

    expect(html).toContain("接入总控台");
    expect(html).toContain("密钥状态矩阵");
    expect(html).toContain("RAG 模块健康");
    expect(html).toContain("数据库权限边界");
    expect(html).toContain("运行策略");
  });
});

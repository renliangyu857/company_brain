# FF-CompanyBrain · 企业知识中枢 — 产品需求文档（PRD）

> 版本：v2.0（第二节课使用者交付版）　|　类型：产品需求文档
> 一句话：一套本地可部署、覆盖全场景的企业级 RAG 解决方案——**员工只管问，答案带依据；管理员按场景建库，全程不碰技术黑话。**
>
> **第二节课范围**：本课在第一节课（整体架构 + Traditional/Native RAG）基础上，**深入 nano-brain（个人知识库）与 GraphRAG（关系知识库）两条链路**，走完整的「前台上传 → 后台审批入库 → 前台问答检索 → 后台增删改治理」端到端闭环。产品全貌仍是三链路（见下），本 PRD 覆盖整体产品需求。

---

## 1. 产品定位

FF-CompanyBrain 是一个**本地运行的多知识库链路平台**：把三条相互独立、各有所长的 RAG（检索增强生成）链路，收进同一个产品工作台，用统一身份、统一 API 和 Agent Gateway 组织起来。

- **对外定位**：覆盖全场景的企业级 RAG 解决方案——不同场景用最合适的知识库方案（知识沉淀 / 关系发现 / 文档证据），但**用户永远不需要懂 RAG**。
- **只有一个管理员层级**：管理员拥有所有知识库链路的完整管理权限，不设分级/局部管理员。
- **产品第一原则**：技术不应成为用户理解产品的前置条件。产品形态必须完成一个闭环——**用户带着问题进来 → 产品告诉他从哪开始 → 引导他完成处理 → 给出清晰结果和收益**。

### 1.1 三条链路 ↔ 三个业务身份（对外永不暴露算法名）

| RAG 链路（技术真名，仅"技术架构页"露出） | 对外业务身份 | 定位与典型场景 |
|---|---|---|
| Gbrain / 知识页型 RAG（Nano Brain，TypeScript） | **个人知识库** | 知识沉淀 + 可浏览 wiki + 可信问答；团队经验、研究写作。入库=**原文直建知识页**（不做 LLM 编译）+ 切片 embedding；关联=**手写双链 `[[]]`（manual）+ 入库后自动 `auto_link`（auto，标题提及/语义相似）**；另有 fact 事实审核 |
| GraphRAG（Python/FastAPI + LightRAG） | **关系知识库** | 关系发现 / 客户画像 / 尽调 / 垂直领域关系密集。建图两路：**CSV/xlsx 结构化直灌**（逐字确定、不过 LLM）+ **md/txt 文本 LLM 抽取**（抽取语言约束简体中文）；多跳关系问答 + 图谱治理台 |
| 传统 RAG / NaiveRAG（Python/FastAPI） | **文档资料库** | 制度 / 合同 / 报告 / 表格等正式文档的检索与证据（第一节课主讲） |

> 去黑话到底：日常前后台一律不出现 `NaiveRAG / GraphRAG / 编译式RAG / embedding / chunk / 向量 / 实体抽取 / TopK` 等词；参数封装为业务档位。

---

## 2. 目标用户（Persona）

| 角色 | 所在形态 | 核心诉求 |
|---|---|---|
| **企业员工** | 前台（业务消费） | 带问题进来 → 一个答案 + 依据；或像翻 wiki 一样浏览已沉淀的知识 |
| **知识库管理员** | 后台（建库管理） | 按场景把资料建成知识库、看得见建库过程、调得动效果、上线给员工用 |
| **业务/技术买家** | 定位层（官网 Hero） | 判断这套方案能否覆盖自己的各类场景 |

---

## 3. 核心原则（约束所有页面与文案）

1. **建库显性、问答透明**：建库时"方案"是有价值的选择（显性）；问答时方案"看不见"（只见答案与依据）。
2. **前台/后台是两套独立形态**：前台=业务消费（极简、藏引擎、重溯源）；后台=建库管理（显性方案、可视化管道、业务档位）。按权限 gated，导航与视觉都分开。
3. **场景驱动**：用户带场景/痛点进来 → 产品推荐方案 → 引导建成可用知识库。
4. **去黑话到底**：方案名、过程词、参数、状态全部业务语言，参数封成业务档位，不暴露裸参数。
5. **答案必带依据**：前台问答一律带来源溯源（Citation & Attribution 为标配）。
6. **统一一个"问"的门 + 三库各自原生姿势**：文档=搜、个人=读、关系=问(强溯源)+探；禁止三库都退化成同款聊天框。

---

## 4. 产品形态与信息架构

整体心智模型 = **三个层 + 一个枢纽**：

| 层 | 给谁 | 干什么 |
|---|---|---|
| 定位层（官网 Hero） | 买家/决策者 | 讲"全场景、按需选方案" |
| 痛点向导（枢纽） | 管理员/买家 | 选场景 → 推荐方案 → 去建库 |
| 后台（建库管理） | 知识库管理员 | 建库、调档位、上线 |
| 前台（业务消费） | 企业员工 | 问 / 浏览知识 |

### 4.1 前台（业务消费）· 导航极简三项

- **问公司大脑（统一问答）**：一个问答框打所有库，系统自动跨已建知识库检索，用户无感选引擎；**答案必带"依据"**，形态按命中链路自适应（文档库→段落高亮+文件链接；关系库→源段溯源为主+可选关系视图；个人库→链接到可浏览知识条目）；按场景/部门给示例问题。
- **浏览知识（个人知识库的消费形态）**：自动生成的知识条目页（概览→下钻→互链，像 wiki）；每个条目可直接在其上追问；条目内容溯源回原始资料。
- **我的**：我问过的、我收藏的条目、我提交待审核的知识线索（员工贡献入口，极简）。

### 4.2 后台（建库管理）· 按管理域分区

- **知识库（列表）**：每个知识库一张卡=业务命名 + 方案 badge（关系型/文档型/知识沉淀型）+ 状态 + 资料量 + 最近更新；「新建知识库」进痛点向导。
- **建库工作台（核心）**：一条看得见的线性管道 `①资料 → ②整理预览 → ③设置 → ④试问`。
  - 文件状态网格：待处理 / 处理中 / 已就绪 / 失败可重试。
  - 关键步骤可预览 + 人工干预（文档型=段落预览；关系型=对象与关联预览，可改/删/合并；个人型=知识条目预览）。
  - 参数=业务档位/滑块 + 白话（取证范围/匹配严格度/整理粒度），不暴露裸参数；不可逆项（如语义索引方式）向导早期前置提示。
  - **先试问再上线**：满意再上线到前台问答场景。
- **问答场景**：把一个/多个知识库组合成前台的一个"问答场景"，配示例问题、可见范围/权限。
- **数据源 / 用户与权限 / 运行与诊断**：资料接入与同步；单一管理员层级 + 员工；处理失败/资料更新/问答质量回看——**唯一保留技术面、仅管理员可见**。

### 4.3 痛点向导（枢纽 · 差异化亮点）

入口：官网 Hero「按你的场景选方案」+ 后台「新建知识库」。
流程：**问场景 → 推荐方案 + 为什么 + 预期效果 → 一键进建库向导（预填该方案合理默认）**。
场景 → 方案映射：知识沉淀/可信问答 → 个人知识库；客户画像/组织关系/尽调 → 关系知识库；制度/合同/报告/表格 → 文档资料库。

---

## 5. 系统架构

### 5.1 分层与模块边界

```
apps/
  api/            统一平台 API：身份鉴权 + 模块 HTTP 分发（不碰模块数据库）
  web/            Next.js 前端控制台（前台消费 + 后台管理）
  agent-gateway/  Agent 会话、SSE、checkpoint、MCP 工具编排
modules/
  nano-brain/     个人知识库（Gbrain）HTTP API + MCP Server
  traditional-rag/文档资料库（Naive）HTTP API + MCP Server
  graph-rag/      关系知识库（GraphRAG/LightRAG）HTTP API + MCP Server
packages/
  contracts/      平台共享类型
  gateway/        模块注册与 HTTP 分发
  identity/       用户、登录、Bearer Token、管理员标记
  platform/       平台业务层：场景、方案模板、后台治理/设置、模块适配、演示数据（@ff/platform，apps/api 依赖）
scripts/          初始化数据库、创建管理员、统一启动、部署预检
```

**架构铁律**：
1. 每个 RAG 模块拥有独立上传、处理、检索、维护链路 + 独立 HTTP API + 独立 MCP Server + 独立 database。
2. 统一 API 只做身份鉴权、请求归一化、模块 HTTP 分发，不直接操作模块数据库。
3. Agent Gateway 不实现 RAG 业务逻辑，只通过模块 MCP Server 编排工具。
4. 前端只访问统一 API 和 Agent Gateway，不绕过平台边界直连模块数据库。
5. 模块之间不相互依赖；共享代码放 `packages/*`。

依赖方向（允许）：`apps/* → packages/*`、`apps/* → modules/* 的公开 HTTP/MCP 边界`、`modules/* → packages/*`。

### 5.2 技术栈

| 层 | 技术 |
|---|---|
| 前端 | Next.js（App Router） |
| 统一后端 | Bun / TypeScript + Hono |
| 包管理 | Bun workspaces |
| Python 模块 | uv + FastAPI |
| Agent 层 | LangChain / LangGraph |
| 数据库 | PostgreSQL（多 database）+ pgvector；GraphRAG 另需 Apache AGE |
| 向量能力 | pgvector |
| 认证 | 用户名密码 + Bearer Token |
| embedding | OpenRouter OpenAI-compatible API |
| 运行方式 | 纯本地进程 |

### 5.3 服务拓扑（本地默认端口，以 `.env` 为准）

| 服务 | 默认地址 | 说明 |
|---|---|---|
| Web | http://localhost:3000 | Next.js 前端 |
| API | http://localhost:3001 | 统一平台 API |
| Agent Gateway | http://localhost:3002 | Agent 会话、SSE、运行追溯 |
| Nano Brain HTTP | http://127.0.0.1:8100 | 个人知识库模块 |
| Traditional RAG HTTP | http://127.0.0.1:8101 | 文档资料库模块 |
| GraphRAG HTTP | http://127.0.0.1:8102 | 关系知识库模块 |

模块间调用注入内部 header（`X-FF-Internal-Token` / `X-FF-User-Id` / `X-FF-Username` / `X-FF-Is-Admin`），模块校验 `RAG_INTERNAL_TOKEN` 后在内部自行做权限判断。

---

## 6. 数据与权限模型

- **身份**：用户名密码登录 → Bearer Token；单一管理员层级 + 普通员工。
- **知识库权限**：source 分 private / public；文档、chunk、表格、图谱都通过所属 source 做权限过滤；权限过滤在后端查询/服务边界完成，不依赖前端隐藏入口。
- **数据隔离**：每个模块独立 database；GraphRAG 每个 source 映射一个 LightRAG workspace；平台 API 与 Agent Gateway 都不得直接访问模块数据库。

---

## 7. 部署与运行（详见 README.md）

### 7.1 环境准备
Bun、uv、PostgreSQL 17、pgvector、Python 3.11+；GraphRAG 完整能力需为 PostgreSQL 安装 Apache AGE。

### 7.2 首次启动
```bash
cp .env.example .env      # 按注释填写数据库 URL、端口、embedding/agent 的 API Key、管理员账号
bun install
bun run postgres:dev      # macOS 本地 PostgreSQL（可选）
bun run db:init           # 创建并迁移所有数据库
bun run admin:create      # 创建默认管理员
bun run dev:all           # 一个终端启动完整本地服务栈
# 打开 http://localhost:3000
```

### 7.3 部署预检
```bash
bun run deploy            # install → uv sync → tsc → web build → db:init → admin:create
# 轻量预检（不装依赖/不改库/不建管理员）：
./scripts/deploy.sh --skip-install --skip-db --skip-admin
```

### 7.4 关键配置项（`.env`）
- 数据库：`POSTGRES_ADMIN_URL` 及各模块 `*_DATABASE_URL`（`AGENT_DATABASE_URL` 必须是独立 database）。
- 内部凭据：`RAG_INTERNAL_TOKEN`（部署必须改成非默认值）。
- 模型：`EMBEDDING_*`、`AGENT_*`（OpenRouter 兼容）；PDF 解析需 `MINERU_API_KEY`。
- 管理员：`ADMIN_USERNAME` / `ADMIN_PASSWORD`。
- 安全红线：`*_API_KEY`、`ADMIN_PASSWORD` 只放本地 `.env` 或部署密钥系统，禁止提交 git。

> 网络提示：`next build` 使用 `next/font` 拉取 Google Fonts，网络受限会构建失败——非代码错误。

---

## 8. 非功能需求与约束

- **可理解性**：全程去技术黑话，用"解决什么问题 + 什么结果"表达。
- **可追溯性**：前台问答答案必带依据（来源溯源）。
- **可维护性**：模块边界清晰、依赖方向单向、共享代码集中在 `packages/*`。
- **可移植性**：服务间调用全 env 化，迁云只改 `*_HTTP_URL` / `*_DATABASE_URL`，业务代码零改。
- **本地优先**：纯本地进程运行；生产环境用 systemd / supervisord / Docker Compose / PM2 等托管。

---

## 9. 术语去黑话对照（节选）

| 技术黑话 | 产品语言 |
|---|---|
| chunk / 切分 | 把资料整理成段落 / 整理粒度（细↔粗） |
| embedding / 向量化 | 建立语义索引 / "系统读你的内容" |
| TopK / 召回数量 | 取证范围（聚焦↔全面） |
| 相似度阈值 | 匹配严格度（松↔严） |
| 实体/关系抽取 | 识别关键对象与它们的关联 |
| NaiveRAG / GraphRAG / 编译式RAG | 文档资料库 / 关系知识库 / 个人知识库（真名仅技术架构页） |

---

_本 PRD 用于使用者理解与部署 FF-CompanyBrain 项目。产品形态以本文与 `README.md`（部署手册）为准；具体 API 见 `docs/API.md`、模块文档见 `modules/*/docs/`。_

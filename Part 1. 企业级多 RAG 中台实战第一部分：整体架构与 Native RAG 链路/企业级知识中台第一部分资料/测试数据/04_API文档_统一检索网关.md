# 统一检索网关 UniGateway · API 参考文档

**产品**：ZhiYun-Brain v3.2.1
**网关版本**：UniGateway 2.4.0
**更新日期**：2026-05-20
**Base URL**：`https://{your-instance}/api`

---

## 概述

UniGateway 是智云大脑统一对外的 REST API 入口，所有检索与文档管理请求均通过本网关路由至对应引擎模块。网关负责 API Key 鉴权、请求限流（默认 QPS=500）与模块分发。

### 鉴权方式

所有接口均需在请求头携带 API Key：

```
X-ZhiYun-Key: <your_api_key>
```

未携带或 Key 无效时，接口返回 HTTP 401，响应体中 `code` 字段为 `AUTH-0001`。

### 通用响应结构

```json
{
  "code": "OK",
  "request_id": "req-20260520-abc123",
  "data": { ... },
  "latency_ms": 87
}
```

错误响应：

```json
{
  "code": "ERR-XXXX",
  "message": "错误描述",
  "request_id": "req-20260520-xyz999"
}
```

---

## 接口一：文档入库

### POST `/v1/ingest/document`

将文档提交至智云大脑进行解析、分块、向量化与图谱抽取（如已启用 GraphCore 模块）。

#### 请求参数

| 参数名 | 类型 | 必填 | 说明 |
|---|---|---|---|
| `file` | multipart/file | 是 | 文档文件，支持 PDF、Word、Markdown、TXT |
| `source_id` | string | 是 | 文档来源标识，用于权限隔离与溯源，格式建议 `{tenant}-{biz}-{seq}` |
| `title` | string | 否 | 文档标题，为空时自动从文件名提取 |
| `tags` | string[] | 否 | 标签列表，支持后续按标签过滤检索结果 |
| `extract_graph` | boolean | 否 | 是否触发图谱实体抽取，默认 `false`；启用后处理耗时增加 |
| `chunk_size` | integer | 否 | 分块大小（字符数），默认 512，范围 128-2048 |
| `chunk_overlap` | integer | 否 | 分块重叠（字符数），默认 64，建议设为 chunk_size 的 10%-15% |

#### curl 示例

```bash
curl -X POST https://{your-instance}/api/v1/ingest/document \
  -H "X-ZhiYun-Key: zy-prod-xxxxxxxxxxxx" \
  -F "file=@/path/to/report.pdf" \
  -F "source_id=northbank-compliance-001" \
  -F "title=2026年Q1合规检查报告" \
  -F "extract_graph=true" \
  -F "tags=合规,监管,Q1"
```

#### 响应示例

```json
{
  "code": "OK",
  "request_id": "req-20260520-ing001",
  "data": {
    "document_id": "doc-a3f8c12e",
    "source_id": "northbank-compliance-001",
    "status": "processing",
    "chunks_estimated": 48,
    "graph_extraction": "queued",
    "created_at": "2026-05-20T09:12:33Z"
  },
  "latency_ms": 312
}
```

> **注意**：文档入库为异步操作，`status: "processing"` 表示已进入处理队列。文档完全可检索通常需要 30 秒至 5 分钟，取决于文档大小与是否启用图谱抽取。可通过 `GET /v1/ingest/status/{document_id}` 查询处理进度（本文档后续版本补充该接口）。

---

## 接口二：混合检索

### POST `/v1/retrieve/hybrid`

调用三路召回（向量 + 全文 + 表格）并通过 RRF 融合返回最相关文档块列表。这是最常用的检索接口，适合大多数问答与知识检索场景。

#### 请求参数

| 参数名 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `query` | string | 是 | — | 检索问题或关键词，支持中英文混合 |
| `top_k` | integer | 否 | 10 | 最终返回的文档块数量，范围 1-50 |
| `candidate_limit` | integer | 否 | 200 | 各路召回的候选集大小，值越大召回质量越高但延迟增加 |
| `rrf_k` | integer | 否 | 60 | RRF 融合平滑因子，一般无需修改；降低可提升高排名文档权重 |
| `source_id` | string | 否 | — | 限定检索范围为指定来源文档，为空时跨全库检索 |
| `mode` | string | 否 | `"default"` | 检索模式，可选值：`"default"` / `"rerank"` / `"fast"` |
| `filters` | object | 否 | — | 元数据过滤条件，如 `{"tags": ["合规"], "created_after": "2026-01-01"}` |
| `include_metadata` | boolean | 否 | `true` | 响应是否包含 chunk 元数据（文档标题、页码、标签等） |

#### curl 示例

```bash
curl -X POST https://{your-instance}/api/v1/retrieve/hybrid \
  -H "X-ZhiYun-Key: zy-prod-xxxxxxxxxxxx" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "检索延迟优化方案",
    "top_k": 5,
    "candidate_limit": 200,
    "rrf_k": 60,
    "source_id": "northbank-compliance-001",
    "mode": "default"
  }'
```

#### 响应示例

```json
{
  "code": "OK",
  "request_id": "req-20260520-hyb002",
  "data": {
    "query": "检索延迟优化方案",
    "total_candidates": 47,
    "results": [
      {
        "chunk_id": "chk-f7a2b891",
        "document_id": "doc-a3f8c12e",
        "source_id": "northbank-compliance-001",
        "text": "P99 检索延迟受图谱实体抽取耗时影响显著，建议优先对高频查询路径启用缓存……",
        "score": 0.9341,
        "rank_vector": 1,
        "rank_fulltext": 4,
        "rank_table": null,
        "metadata": {
          "title": "2026年Q1合规检查报告",
          "page": 12,
          "tags": ["合规", "监管", "Q1"],
          "created_at": "2026-05-20T09:12:33Z"
        }
      },
      {
        "chunk_id": "chk-c3d1e456",
        "document_id": "doc-b9c0d734",
        "source_id": "northbank-compliance-001",
        "text": "……向量维度不匹配（ERR-4096）是导致检索请求批量失败的常见原因，需确保 embedding 模型版本一致。",
        "score": 0.8812,
        "rank_vector": 2,
        "rank_fulltext": 7,
        "rank_table": null,
        "metadata": {
          "title": "运维手册-检索故障排查",
          "page": 3,
          "tags": ["运维", "故障"],
          "created_at": "2026-04-15T14:30:00Z"
        }
      }
    ]
  },
  "latency_ms": 134
}
```

---

## 接口三：纯向量检索

### POST `/v1/retrieve/vector`

仅使用向量余弦相似度进行检索，不融合全文与表格通道。适合对语义相似度要求高、对关键词精确匹配无要求的场景（如问答推荐、文档去重）。

#### 请求参数

| 参数名 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `query` | string | 是 | — | 检索文本，将实时向量化后用于相似度计算 |
| `top_k` | integer | 否 | 10 | 返回最相似的 chunk 数量，范围 1-100 |
| `candidate_limit` | integer | 否 | 500 | pgvector HNSW 搜索候选集大小（`ef_search` 参数） |
| `source_id` | string | 否 | — | 限定检索范围，为空跨全库 |
| `threshold` | float | 否 | 0.0 | 余弦相似度下限过滤，低于阈值的结果不返回，范围 0.0-1.0 |
| `include_vector` | boolean | 否 | `false` | 是否在响应中返回原始向量（调试用，生产环境建议关闭） |

#### curl 示例

```bash
curl -X POST https://{your-instance}/api/v1/retrieve/vector \
  -H "X-ZhiYun-Key: zy-prod-xxxxxxxxxxxx" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "怎么让搜索更快",
    "top_k": 8,
    "candidate_limit": 500,
    "threshold": 0.65
  }'
```

#### 响应示例

```json
{
  "code": "OK",
  "request_id": "req-20260520-vec003",
  "data": {
    "query": "怎么让搜索更快",
    "results": [
      {
        "chunk_id": "chk-a1b2c3d4",
        "document_id": "doc-e5f6g7h8",
        "source_id": "internal-ops-guide",
        "text": "降低检索延迟的核心方法包括：调整 HNSW 索引参数 ef_construction、对高频查询启用 Redis 结果缓存、以及将 candidate_limit 从默认值降低至 100……",
        "score": 0.8923,
        "metadata": {
          "title": "检索性能调优指南",
          "page": 7
        }
      }
    ]
  },
  "latency_ms": 58
}
```

---

## 接口四：图谱检索

### POST `/v1/retrieve/graph`

基于知识图谱进行实体关系查询，支持多跳推理。适合"A 和 B 是什么关系""某实体关联的所有合同"等结构化关系查询场景。**需提前启用 GraphCore 模块并完成图谱构建。**

#### 请求参数

| 参数名 | 类型 | 必填 | 默认值 | 说明 |
|---|---|---|---|---|
| `query` | string | 是 | — | 自然语言查询，系统自动转换为图遍历逻辑 |
| `top_k` | integer | 否 | 5 | 返回的图谱子图/关系条数 |
| `max_hops` | integer | 否 | 2 | 图遍历最大跳数，值越大覆盖越广但延迟越高 |
| `entity_types` | string[] | 否 | — | 限定实体类型过滤，如 `["Person", "Contract", "Product"]` |
| `source_id` | string | 否 | — | 限定图谱范围（按文档来源隔离），为空跨全图查询 |
| `mode` | string | 否 | `"local"` | 图谱检索模式：`"local"`（本地图）/ `"global"`（全局摘要）/ `"hybrid"` |
| `candidate_limit` | integer | 否 | 100 | 图遍历候选实体上限 |

#### curl 示例

```bash
curl -X POST https://{your-instance}/api/v1/retrieve/graph \
  -H "X-ZhiYun-Key: zy-prod-xxxxxxxxxxxx" \
  -H "Content-Type: application/json" \
  -d '{
    "query": "林深负责设计了哪些模块",
    "top_k": 5,
    "max_hops": 2,
    "entity_types": ["Person", "Module"],
    "mode": "local"
  }'
```

#### 响应示例

```json
{
  "code": "OK",
  "request_id": "req-20260520-grph004",
  "data": {
    "query": "林深负责设计了哪些模块",
    "graph_mode": "local",
    "entities": [
      {
        "entity_id": "ent-person-linshen",
        "type": "Person",
        "name": "林深",
        "attributes": {"role": "CTO", "title": "联合创始人"}
      },
      {
        "entity_id": "ent-product-brain",
        "type": "Product",
        "name": "智云大脑",
        "attributes": {"version": "v3.2.1"}
      }
    ],
    "relations": [
      {
        "from": "林深",
        "relation": "主导设计",
        "to": "智云大脑",
        "evidence_chunk_id": "chk-eco-001",
        "confidence": 0.97
      },
      {
        "from": "林深",
        "relation": "架构规划",
        "to": "UniGateway",
        "evidence_chunk_id": "chk-eco-003",
        "confidence": 0.91
      }
    ],
    "subgraph_nodes": 6,
    "subgraph_edges": 8
  },
  "latency_ms": 423
}
```

---

## 错误码参考

| 错误码 | HTTP 状态 | 含义 | 建议处理 |
|---|---|---|---|
| `AUTH-0001` | 401 | API Key 无效或未携带 | 检查 Key 是否正确及是否已过期 |
| `RATE-0001` | 429 | 请求频率超限 | 降低请求频率或申请提升 QPS 配额 |
| `ERR-4096` | 400 | 向量维度不匹配 | 检查 embedding 模型是否与建库时一致（固定 1024 维） |
| `ERR-5012` | 504 | 图谱实体抽取超时 | 缩短文档长度或增加 `entity_extraction_timeout` 配置 |
| `ERR-3001` | 503 | embedding 限流（上游 OpenRouter） | 稍后重试，或联系管理员检查 OpenRouter 配额 |
| `GRAPH-0001` | 422 | GraphCore 模块未启用 | 在配置中启用 `graph.enabled: true` 并重启服务 |
| `INGEST-0002` | 415 | 不支持的文档格式 | 当前支持 PDF、Word、Markdown、TXT，其余格式需转换 |

---

## 变更日志

### UniGateway 2.4.0（2026-05-20）
- 新增 `/v1/retrieve/graph` 接口 `mode` 参数（`local` / `global` / `hybrid`）
- `/v1/retrieve/hybrid` 新增 `filters` 对象支持元数据过滤
- 修复 `rrf_k=60` 在候选集 <60 时出现除零错误的 bug

### UniGateway 2.3.0（2026-03-15）
- `/v1/ingest/document` 新增 `chunk_overlap` 参数
- 全接口响应体新增 `latency_ms` 字段

### UniGateway 2.2.0（2026-01-10）
- 初始版本，支持 `/v1/retrieve/hybrid`、`/v1/retrieve/vector`、`/v1/ingest/document`

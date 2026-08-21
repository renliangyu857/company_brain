# 统一检索网关 API 文档

统一检索网关对外提供标准检索接口，屏蔽底层三条 RAG 链路的差异，应用层只需调用统一端点。

## POST /v1/retrieve/hybrid

混合检索接口，返回关键词与向量融合后的结果。

请求参数：

- `query`（string，必填）：检索问题文本。
- `top_k`（int，默认 10）：返回结果条数。
- `rerank`（bool，默认 true）：是否对候选做重排。
- `source_ids`（array，可选）：限定检索的知识库来源，空则全库。
- `min_score`（float，默认 0.4）：相似度下限，低于此分数的结果被过滤。

## 响应

返回 `results` 数组，每条含 `content`、`score`、`source_id`、`knowledge_type`（document / graph / knowledge_page）。

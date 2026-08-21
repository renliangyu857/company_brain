// 004 · T5 · nano 维度刷新(AM-414,低优先,排最后)。FR-178/179:
// 同模型名换维度 → 旧 chunk 被判 stale、维度不一致待刷新计数暴露、重嵌后收敛(不再永久被向量路排除)。
// 纯 config + DB,无网络:getEmbeddingConfig 仅校验 env 存在;固定测试 model/dimensions 使 staleness 确定。
import { afterAll, afterEach, beforeAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import { closeNanoBrainPool, getNanoBrainPool } from "../../../db";
import { migrateNanoBrainDatabase } from "../../../migrations";
import { buildRefreshEmbeddingsPlan } from "./refresh-embeddings";

const TEST_MODEL = "am414-test-model";
const TARGET_DIM = 8;
const saved: Record<string, string | undefined> = {};

beforeAll(async () => {
  // 固定 embedding config(仅 config 校验,不触网),使 stale 判据由 seed 数据确定。
  for (const key of ["EMBEDDING_BASE_URL", "EMBEDDING_API_KEY", "EMBEDDING_MODEL", "EMBEDDING_DIMENSIONS", "EMBEDDING_PROVIDER"]) {
    saved[key] = process.env[key];
  }
  process.env.EMBEDDING_PROVIDER = "openai-compatible";
  process.env.EMBEDDING_BASE_URL = "http://am414.test";
  process.env.EMBEDDING_API_KEY = "am414-test-key";
  process.env.EMBEDDING_MODEL = TEST_MODEL;
  process.env.EMBEDDING_DIMENSIONS = String(TARGET_DIM);
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  for (const [key, value] of Object.entries(saved)) {
    if (value === undefined) delete process.env[key];
    else process.env[key] = value;
  }
  await closeNanoBrainPool();
});

let sourceId: string;
afterEach(async () => {
  if (sourceId) {
    await getNanoBrainPool().query(`DELETE FROM sources WHERE id = $1`, [sourceId]);
  }
});

const vectorLiteral = (dim: number) => `[${Array(dim).fill(0).join(",")}]`;

test("test_am414_dimension_change_stale_refresh_reembed", async () => {
  const token = `dim${randomUUID().slice(0, 8)}`;
  const pool = getNanoBrainPool();
  sourceId = randomUUID();
  const pageId = randomUUID();
  const staleChunkId = randomUUID();
  const freshChunkId = randomUUID();

  await pool.query(
    `INSERT INTO sources (id, name, kind, owner_user_id, created_by) VALUES ($1, $2, 'public', NULL, 'admin')`,
    [sourceId, `am414-${token}`],
  );
  await pool.query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by)
     VALUES ($1, $2, $3, '标题', '正文', $4, 'admin', 'admin')`,
    [pageId, sourceId, `slug-${token}`, `hash-${token}`],
  );
  // chunk A:**同模型名**(TEST_MODEL)但**旧维度**(4 ≠ 目标 8)→ 旧判据(仅比 model 名)会漏,新判据须判 stale。
  await pool.query(
    `INSERT INTO chunks (id, page_id, source_id, slug, chunk_index, chunk_text, content_hash, embedding, embedding_model)
     VALUES ($1, $2, $3, $4, 0, $5, $6, $7::vector, $8)`,
    [staleChunkId, pageId, sourceId, `slug-${token}`, "旧维度内容", `ca-${token}`, vectorLiteral(4), TEST_MODEL],
  );
  // chunk B:同模型名 + 正确维度(8)→ 不 stale。
  await pool.query(
    `INSERT INTO chunks (id, page_id, source_id, slug, chunk_index, chunk_text, content_hash, embedding, embedding_model)
     VALUES ($1, $2, $3, $4, 1, $5, $6, $7::vector, $8)`,
    [freshChunkId, pageId, sourceId, `slug-${token}`, "新维度内容", `cb-${token}`, vectorLiteral(TARGET_DIM), TEST_MODEL],
  );

  const plan = await buildRefreshEmbeddingsPlan(sourceId);
  // 旧维度 chunk 被判 stale ≥ 1(同模型名也逃不掉维度判据)。
  expect(plan.staleChunks.some((c) => c.id === staleChunkId)).toBe(true);
  // 正确维度 chunk 不 stale(不误伤)。
  expect(plan.staleChunks.some((c) => c.id === freshChunkId)).toBe(false);
  // 维度不一致待刷新计数暴露(FR-179,不静默)。
  expect(plan.dimensionMismatchChunks).toBeGreaterThanOrEqual(1);
  expect(plan.targetDimensions).toBe(TARGET_DIM);

  // 重嵌收敛:把旧 chunk 重嵌到目标维度(模拟 refresh 相位的 updateChunkEmbedding)。
  await pool.query(
    `UPDATE chunks SET embedding = $2::vector WHERE id = $1`,
    [staleChunkId, vectorLiteral(TARGET_DIM)],
  );
  const planAfter = await buildRefreshEmbeddingsPlan(sourceId);
  // 收敛:不再 stale —— 旧内容重回向量可检索维度空间,非永久被 vector_dims=$5 硬过滤排除(FR-179)。
  expect(planAfter.staleChunks.some((c) => c.id === staleChunkId)).toBe(false);
  expect(planAfter.dimensionMismatchChunks).toBe(0);
  // 维度现 = 目标维度 → 通过 vectorSearch 的 vector_dims(embedding)=$5 硬过滤,可被向量召回。
  const dims = await pool.query<{ d: number }>(`SELECT vector_dims(embedding) AS d FROM chunks WHERE id = $1`, [staleChunkId]);
  expect(Number(dims.rows[0]!.d)).toBe(TARGET_DIM);
});

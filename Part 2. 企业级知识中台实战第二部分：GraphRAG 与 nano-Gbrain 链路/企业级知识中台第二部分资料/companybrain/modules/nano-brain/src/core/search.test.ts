// 004 · T1 · P0-7 fact 接检索面(AM-401/403/404)。
// 断言口径 = declared 用户可观察结果:审核前后同问句召回对比 / 生命周期四态检索面一致 / 权限不回退。
// embedding 服务本环境不可达:测试内**卸掉 EMBEDDING_BASE_URL 强制向量路即时降级**,
// 专验**关键词召回路**——正是 P0-7 的核心修复(审核通过 fact 立即可关键词召回,不再是黑洞),
// 且顺带坐实"向量路降级不连坐关键词路"(FR-171 机制,可见文案归 T3)。
//
// 尾部 describe(I102/I110)= repo 独有归一化单测(纯函数,无 DB):source_id 空串显式拒绝、
// page_ids 场景级隔离入参校验。main→repo 迁移合并保留(两套覆盖不同层,均不可丢)。
import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "../db";
import { migrateNanoBrainDatabase } from "../migrations";
import { reviewFactSubmission } from "./fact-review";
import { submitFactSubmission } from "./fact-submissions";
import { NANO_SEMANTIC_DEGRADED_NOTE, normalizePageIds, normalizeSourceId, searchNanoBrain } from "./search";
import { createPublicSource, NanoBrainError } from "./sources";

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx("admin-t1", true);

let savedBaseUrl: string | undefined;
beforeAll(async () => {
  savedBaseUrl = process.env.EMBEDDING_BASE_URL;
  delete process.env.EMBEDDING_BASE_URL; // getEmbeddingConfig 即时抛错 → 向量路瞬时降级,不等远程超时。
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  if (savedBaseUrl !== undefined) process.env.EMBEDDING_BASE_URL = savedBaseUrl;
  await closeNanoBrainPool();
});

async function submitPending(token: string): Promise<{ sourceId: string; submissionId: string }> {
  const source = await createPublicSource(admin, { name: `t1-${token}` });
  const submission = await submitFactSubmission(ctx(`sub-${token}`, false), {
    targetSourceId: source.id,
    rawClaim: `线索 ${token}`,
  });
  return { sourceId: source.id, submissionId: submission.id };
}

async function factHits(user: UserContext, query: string) {
  const res = await searchNanoBrain(user, { query });
  return res.results.filter((r) => r.resultType === "fact");
}

test("test_am401_fact_recallable_after_approve", async () => {
  const token = `recall${randomUUID().slice(0, 8)}`;
  const { submissionId } = await submitPending(token);

  // 审核前:仅有 submission、无 fact 行 → 同一问句召回不到该 fact(before = 0)。
  expect((await factHits(admin, token)).length).toBe(0);

  const review = await reviewFactSubmission(admin, {
    submissionId,
    action: "approve",
    approvedFact: {
      entity_slug: `ent-${token}`,
      fact: `${token} 的权威事实正文`,
      kind: "fact",
      confidence: 0.9,
      notability: "high",
      claim_metric: "营收",
      claim_value: 12.3,
      claim_unit: "亿元",
    },
  });

  // 审核后:同一问句召回到该 fact 作为证据(after ≥ 1),matchTypes 可辨 fact 来源。
  const hits = await factHits(admin, token);
  expect(hits.length).toBeGreaterThanOrEqual(1);
  const mine = hits.find((h) => h.factId === review.fact!.id);
  expect(mine).toBeTruthy();
  expect(mine!.matchTypes).toContain("fact-keyword");
  expect(mine!.knowledgeType).toBe("审核事实");
  expect(mine!.entitySlug).toBe(`ent-${token}`);
});

test("test_am403_fact_lifecycle_four_states_retrieval_sync", async () => {
  // 未审(submitted):无 fact 行 → 不可检索 = 0。
  const pTok = `pending${randomUUID().slice(0, 8)}`;
  await submitPending(pTok);
  expect((await factHits(admin, pTok)).length).toBe(0);

  // 通过(approve):立即可检索 ≥ 1。
  const aTok = `approved${randomUUID().slice(0, 8)}`;
  const a = await submitPending(aTok);
  await reviewFactSubmission(admin, {
    submissionId: a.submissionId,
    action: "approve",
    approvedFact: { fact: `${aTok} 正文`, kind: "fact", confidence: 0.9, notability: "high", entity_slug: `ent-${aTok}` },
  });
  expect((await factHits(admin, aTok)).length).toBeGreaterThanOrEqual(1);

  // 驳回(reject):不进检索面 = 0。
  const rTok = `rejected${randomUUID().slice(0, 8)}`;
  const r = await submitPending(rTok);
  await reviewFactSubmission(admin, { submissionId: r.submissionId, action: "reject", reviewComment: "证据不足" });
  expect((await factHits(admin, rTok)).length).toBe(0);

  // 失效(valid_until 过期):从检索面移除 = 0。
  const eTok = `expired${randomUUID().slice(0, 8)}`;
  const e = await submitPending(eTok);
  await reviewFactSubmission(admin, {
    submissionId: e.submissionId,
    action: "approve",
    approvedFact: {
      fact: `${eTok} 正文`,
      kind: "fact",
      confidence: 0.9,
      notability: "high",
      entity_slug: `ent-${eTok}`,
      valid_until: "2020-01-01",
    },
  });
  expect((await factHits(admin, eTok)).length).toBe(0);
});

test("test_am404_fact_recall_permission_no_regression", async () => {
  // 私有 source 上的 fact(直插——绕过"只能提交公共 source"的应用门,专验召回权限谓词)。
  const token = `perm${randomUUID().slice(0, 8)}`;
  const pool = getNanoBrainPool();
  const ownerId = `owner-${token}`;
  const sourceId = randomUUID();
  const submissionId = randomUUID();
  const factId = randomUUID();
  await pool.query(
    `INSERT INTO sources (id, name, kind, owner_user_id, created_by) VALUES ($1, $2, 'private', $3, $3)`,
    [sourceId, `t1-404-${token}`, ownerId],
  );
  await pool.query(
    `INSERT INTO fact_submissions (id, target_source_id, submitted_by, raw_claim, status) VALUES ($1, $2, $3, $4, 'approved')`,
    [submissionId, sourceId, ownerId, `线索 ${token}`],
  );
  await pool.query(
    `INSERT INTO facts (id, source_id, submission_id, entity_slug, fact, kind, confidence, notability, approved_by)
     VALUES ($1, $2, $3, $4, $5, 'fact', 0.9, 'high', $6)`,
    [factId, sourceId, submissionId, `ent-${token}`, `${token} 私有权威事实`, ownerId],
  );

  const owner = ctx(ownerId, false);
  const other = ctx(`other-${token}`, false);
  const hitsOf = async (u: UserContext) => (await factHits(u, token)).filter((h) => h.factId === factId);

  // 越权召回 = 0(非 owner / 非 public / 非 admin 过滤掉,空 source 集不退化为全库)。
  expect((await hitsOf(other)).length).toBe(0);
  // owner 不误伤 ≥ 1;admin 看全部 ≥ 1。
  expect((await hitsOf(owner)).length).toBeGreaterThanOrEqual(1);
  expect((await hitsOf(admin)).length).toBeGreaterThanOrEqual(1);
});

test("test_am409_embedding_failure_no_collateral_keyword_path", async () => {
  // 注入 embedding 失败(beforeAll 已卸 EMBEDDING_BASE_URL)→ 向量路降级为空,
  // 但关键词路(chunk)必须照常返回结果(不连坐),并标"语义检索本次降级"。
  const token = `collateral${randomUUID().slice(0, 8)}`;
  const pool = getNanoBrainPool();
  const sourceId = randomUUID();
  const pageId = randomUUID();
  const chunkId = randomUUID();
  // 公共 source 上直插 page + chunk(带 dummy 向量;关键词路走 ILIKE 不依赖向量)。
  await pool.query(
    `INSERT INTO sources (id, name, kind, owner_user_id, created_by) VALUES ($1, $2, 'public', NULL, 'admin-t1')`,
    [sourceId, `t1-409-${token}`],
  );
  await pool.query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by)
     VALUES ($1, $2, $3, $4, $5, $6, 'admin-t1', 'admin-t1')`,
    [pageId, sourceId, `slug-${token}`, `标题 ${token}`, `正文 ${token}`, `hash-${token}`],
  );
  await pool.query(
    `INSERT INTO chunks (id, page_id, source_id, slug, chunk_index, chunk_text, content_hash, embedding, embedding_model)
     VALUES ($1, $2, $3, $4, 0, $5, $6, $7::vector, 'test-model')`,
    [chunkId, pageId, sourceId, `slug-${token}`, `${token} 的关键词可召回正文`, `chash-${token}`, "[0.1,0.2,0.3,0.4]"],
  );

  const res = await searchNanoBrain(ctx("reader-409", false), { query: token });
  // 关键词路照常返回(不整体报错/空);命中的 chunk 只走关键词、无向量匹配。
  const chunkHit = res.results.find((r) => r.chunkId === chunkId);
  expect(chunkHit).toBeTruthy();
  expect(chunkHit!.matchTypes).toContain("keyword");
  expect(chunkHit!.matchTypes).not.toContain("vector");
  // 向量路降级信号 + 用户可见文案。
  expect(res.vectorDegraded).toBe(true);
  expect(res.degradedNote).toBe(NANO_SEMANTIC_DEGRADED_NOTE);
  expect(res.degradedNote).toContain("语义检索本次降级");
});

// ─── repo 独有归一化单测(I102 / I110,纯函数无 DB)。main→repo 迁移合并保留 ───
function expectInvalidInput(fn: () => unknown): void {
  try {
    fn();
    throw new Error('expected NanoBrainError to be thrown');
  } catch (error) {
    expect(error).toBeInstanceOf(NanoBrainError);
    expect((error as NanoBrainError).code).toBe('invalid_input');
  }
}

describe('normalizeSourceId (I102)', () => {
  test('undefined/null → null，保持不传 source_id 时全库检索语义', () => {
    expect(normalizeSourceId(undefined)).toBeNull();
    expect(normalizeSourceId(null)).toBeNull();
  });

  test('空字符串 "" → 显式拒绝，不再静默回退全库（回归防护）', () => {
    expectInvalidInput(() => normalizeSourceId(''));
  });

  test('纯空白字符串 → 同样按空字符串拒绝', () => {
    expectInvalidInput(() => normalizeSourceId('   '));
  });

  test('合法 source_id 字符串 → 原样（trim 后）返回用于查询过滤', () => {
    expect(normalizeSourceId('  11111111-1111-1111-1111-111111111111  ')).toBe(
      '11111111-1111-1111-1111-111111111111',
    );
  });

  test('非字符串类型 → 视为非法输入拒绝', () => {
    expectInvalidInput(() => normalizeSourceId(123));
    expectInvalidInput(() => normalizeSourceId(true));
    expectInvalidInput(() => normalizeSourceId({}));
  });
});

describe('normalizePageIds (I110 场景级检索隔离)', () => {
  test('undefined/null → null，保持不按 page 过滤（向后兼容）', () => {
    expect(normalizePageIds(undefined)).toBeNull();
    expect(normalizePageIds(null)).toBeNull();
  });

  test('空数组 → null，不误把"无 page"当"匹配零结果"', () => {
    expect(normalizePageIds([])).toBeNull();
  });

  test('非空字符串数组 → trim 后原样返回用于查询隔离', () => {
    expect(normalizePageIds([' p1 ', 'p2'])).toEqual(['p1', 'p2']);
  });

  test('非数组 → 拒绝', () => {
    expectInvalidInput(() => normalizePageIds('p1'));
    expectInvalidInput(() => normalizePageIds(123));
    expectInvalidInput(() => normalizePageIds({}));
  });

  test('数组含非字符串/空串项 → 拒绝', () => {
    expectInvalidInput(() => normalizePageIds(['p1', 123]));
    expectInvalidInput(() => normalizePageIds(['p1', '']));
    expectInvalidInput(() => normalizePageIds(['   ']));
  });
});

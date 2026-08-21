// 004 · T1 · 部分成功可见性(AM-402):fact 嵌入失败 → 结构化数据仍入库(审核不回滚)、
// retrievable=false、审核结果暴露"检索索引待生成"。堵住"嵌入抖动 = fact 丢失"的 P0-7 隐藏坑。
import { afterAll, beforeAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "../db";
import { migrateNanoBrainDatabase } from "../migrations";
import { reviewFactSubmission } from "./fact-review";
import { submitFactSubmission } from "./fact-submissions";
import { createPublicSource } from "./sources";

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx("admin-t1-review", true);

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

test("test_am402_fact_embed_failure_still_ingests_retrievable_pending", async () => {
  const token = `embedfail${randomUUID().slice(0, 8)}`;
  const source = await createPublicSource(admin, { name: `t1-402-${token}` });
  const submission = await submitFactSubmission(ctx(`sub-${token}`, false), {
    targetSourceId: source.id,
    rawClaim: `线索 ${token}`,
  });

  // 强制嵌入失败:卸掉 EMBEDDING_BASE_URL → getEmbeddingConfig 即时抛错。
  const savedBaseUrl = process.env.EMBEDDING_BASE_URL;
  delete process.env.EMBEDDING_BASE_URL;
  let review;
  try {
    review = await reviewFactSubmission(admin, {
      submissionId: submission.id,
      action: "approve",
      approvedFact: {
        entity_slug: `ent-${token}`,
        fact: `${token} 的权威事实正文`,
        kind: "fact",
        confidence: 0.9,
        notability: "high",
      },
    });
  } finally {
    if (savedBaseUrl !== undefined) process.env.EMBEDDING_BASE_URL = savedBaseUrl;
  }

  // 审核未因嵌入抖动回滚:fact 结构化数据入库成功。
  expect(review.fact).toBeTruthy();
  const factId = review.fact!.id;

  // 审核结果暴露"检索索引待生成"状态,不静默丢 fact。
  expect(review.retrievalIndexPending).toBe(true);
  expect(review.retrievalNote).toContain("检索索引待生成");
  expect(review.fact!.retrievable).toBe(false);

  // DB 真相:fact 行存在、retrievable=false、embedding 为空(待补嵌)。
  const pool = getNanoBrainPool();
  const { rows } = await pool.query<{ retrievable: boolean; embedding: unknown }>(
    `SELECT retrievable, embedding FROM facts WHERE id = $1`,
    [factId],
  );
  expect(rows.length).toBe(1);
  expect(rows[0]!.retrievable).toBe(false);
  expect(rows[0]!.embedding).toBeNull();

  // submission 仍标记 approved(审核动作生效,只是索引待补)。
  expect(review.submission.status).toBe("approved");
});

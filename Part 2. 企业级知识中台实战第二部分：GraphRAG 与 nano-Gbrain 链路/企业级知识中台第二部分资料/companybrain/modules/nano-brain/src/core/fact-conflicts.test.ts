// 015 · T4 · 事实冲突检测(AM-1515/1516/1518/1519)
//   五态判据 / 审核时登记不阻断入库+幂等 / 裁决→valid_until→检索面同步 / dream sweep 兜底历史。
import { afterAll, beforeAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "../db";
import { migrateNanoBrainDatabase } from "../migrations";
import { listAuditLogs } from "./audit";
import {
  CONFLICT_REASON,
  judgeFactPair,
  listFactConflicts,
  registerConflictsForFact,
  resolveConflict,
  sweepSourceFactConflicts,
  type FactConflict,
} from "./fact-conflicts";
import { reviewFactSubmission } from "./fact-review";
import { submitFactSubmission } from "./fact-submissions";
import type { NanoFact } from "./facts";
import { searchNanoBrain } from "./search";
import { createPublicSource } from "./sources";

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx("admin-t4-conflicts", true);

type ClaimFields = {
  entity_slug?: string | null;
  claim_metric?: string | null;
  claim_value?: number | null;
  claim_unit?: string | null;
  claim_period?: string | null;
  fact?: string;
};

// 审核路入库一条 approved fact(会触发提交时冲突检测)。
async function approveFact(sourceId: string, claim: ClaimFields): Promise<NanoFact> {
  const token = randomUUID().slice(0, 8);
  const submission = await submitFactSubmission(ctx(`sub-${token}`, false), {
    targetSourceId: sourceId,
    rawClaim: `线索 ${token}`,
  });
  const review = await reviewFactSubmission(admin, {
    submissionId: submission.id,
    action: "approve",
    approvedFact: {
      entity_slug: claim.entity_slug ?? `ent-${token}`,
      fact: claim.fact ?? `${token} 权威事实正文`,
      kind: "fact",
      confidence: 0.9,
      notability: "high",
      claim_metric: claim.claim_metric ?? null,
      claim_value: claim.claim_value ?? null,
      claim_unit: claim.claim_unit ?? null,
      claim_period: claim.claim_period ?? null,
    },
  });
  return review.fact!;
}

// 直接落 facts(绕过审核时检测)= 模拟"冲突规则上线前"的历史数据。
async function insertHistoricalFact(sourceId: string, claim: ClaimFields): Promise<string> {
  const token = randomUUID().slice(0, 8);
  const submission = await submitFactSubmission(ctx(`hist-${token}`, false), {
    targetSourceId: sourceId,
    rawClaim: `历史线索 ${token}`,
  });
  const factId = randomUUID();
  await getNanoBrainPool().query(
    `
      INSERT INTO facts (
        id, source_id, submission_id, entity_slug, fact, kind, confidence, notability,
        claim_metric, claim_value, claim_unit, claim_period, approved_by, approved_at
      )
      VALUES ($1, $2, $3, $4, $5, 'fact', 0.9, 'high', $6, $7, $8, $9, $10, now())
    `,
    [
      factId,
      sourceId,
      submission.id,
      claim.entity_slug ?? null,
      claim.fact ?? `${token} 历史事实正文`,
      claim.claim_metric ?? null,
      claim.claim_value ?? null,
      claim.claim_unit ?? null,
      claim.claim_period ?? null,
      admin.userId,
    ],
  );
  return factId;
}

async function openConflicts(sourceId: string): Promise<FactConflict[]> {
  return listFactConflicts(admin, { sourceId, status: "open" });
}

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

// ── AM-1515:冲突判据五态机械可算,不误报正常演化/单位差异 ──────────────────────
test("test_am1515_conflict_criteria_five_states", () => {
  const entity = "ff-holdings";
  const metric = "营收";

  // ① 同期矛盾(同实体+指标+期,单位一致,8亿 vs 12亿)→ 判冲突。
  const state1 = judgeFactPair(
    { entitySlug: entity, claimMetric: metric, claimValue: 8, claimUnit: "亿", claimPeriod: "2024" },
    { entitySlug: entity, claimMetric: metric, claimValue: 12, claimUnit: "亿", claimPeriod: "2024" },
  );
  expect(state1.conflict).toBe(true);
  expect(state1.reason).toBe(CONFLICT_REASON.SAME_PERIOD_VALUE_MISMATCH);

  // ② 不同期(2024 vs 2025)→ 正常时间演化,不判冲突。
  const state2 = judgeFactPair(
    { entitySlug: entity, claimMetric: metric, claimValue: 8, claimUnit: "亿", claimPeriod: "2024" },
    { entitySlug: entity, claimMetric: metric, claimValue: 12, claimUnit: "亿", claimPeriod: "2025" },
  );
  expect(state2.conflict).toBe(false);
  expect(state2.reason).toBe(CONFLICT_REASON.DIFFERENT_PERIOD);

  // ③ 单位可归一(8亿元 vs 800百万元 → 归一后 8e8 == 8e8)→ 一致则不冲突(按归一后值判)。
  const state3 = judgeFactPair(
    { entitySlug: entity, claimMetric: metric, claimValue: 8, claimUnit: "亿元", claimPeriod: "2024" },
    { entitySlug: entity, claimMetric: metric, claimValue: 800, claimUnit: "百万元", claimPeriod: "2024" },
  );
  expect(state3.conflict).toBe(false);
  expect(state3.reason).toBe(CONFLICT_REASON.WITHIN_TOLERANCE);
  // ③′ 归一后不一致(8亿元 vs 900百万元 = 9e8)→ 才判冲突。
  const state3b = judgeFactPair(
    { entitySlug: entity, claimMetric: metric, claimValue: 8, claimUnit: "亿元", claimPeriod: "2024" },
    { entitySlug: entity, claimMetric: metric, claimValue: 900, claimUnit: "百万元", claimPeriod: "2024" },
  );
  expect(state3b.conflict).toBe(true);

  // ④ 单位不可比(元 vs 百分比,跨量纲组)→ 标记不误报,冲突=false。
  const state4 = judgeFactPair(
    { entitySlug: entity, claimMetric: metric, claimValue: 8, claimUnit: "元", claimPeriod: "2024" },
    { entitySlug: entity, claimMetric: metric, claimValue: 12, claimUnit: "%", claimPeriod: "2024" },
  );
  expect(state4.conflict).toBe(false);
  expect(state4.reason).toBe(CONFLICT_REASON.INCOMPARABLE_UNIT);

  // ⑤ 浮点容差(8.00 vs 8.001,默认相对容差 1% 内)→ 不判冲突。
  const state5 = judgeFactPair(
    { entitySlug: entity, claimMetric: metric, claimValue: 8.0, claimUnit: "亿元", claimPeriod: "2024" },
    { entitySlug: entity, claimMetric: metric, claimValue: 8.001, claimUnit: "亿元", claimPeriod: "2024" },
  );
  expect(state5.conflict).toBe(false);
  expect(state5.reason).toBe(CONFLICT_REASON.WITHIN_TOLERANCE);

  // ⑥ 空断言(entity_slug 或 claim_metric 为空)→ 不参与,冲突=false。
  const state6 = judgeFactPair(
    { entitySlug: null, claimMetric: metric, claimValue: 8, claimUnit: "亿", claimPeriod: "2024" },
    { entitySlug: entity, claimMetric: metric, claimValue: 12, claimUnit: "亿", claimPeriod: "2024" },
  );
  expect(state6.conflict).toBe(false);
  expect(state6.reason).toBe(CONFLICT_REASON.INSUFFICIENT_CLAIM);
});

// ── AM-1516:冲突审核时登记 + 不阻断入库 + 重跑幂等 ────────────────────────────
test("test_am1516_conflict_registered_at_review_not_blocking", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `t4-1516-${token}` });
  const entity = `acme-${token}`;
  const metric = "净利润";

  const fact1 = await approveFact(source.id, {
    entity_slug: entity,
    claim_metric: metric,
    claim_value: 8,
    claim_unit: "亿",
    claim_period: "2024",
  });
  const fact2 = await approveFact(source.id, {
    entity_slug: entity,
    claim_metric: metric,
    claim_value: 12,
    claim_unit: "亿",
    claim_period: "2024",
  });

  // ① 审核时检测 → open 冲突登记 =1(双方 fact_id 记账)。
  const conflicts = await openConflicts(source.id);
  expect(conflicts.length).toBe(1);
  const involved = new Set([conflicts[0]!.factIdA, conflicts[0]!.factIdB]);
  expect(involved.has(fact1.id)).toBe(true);
  expect(involved.has(fact2.id)).toBe(true);
  expect(conflicts[0]!.status).toBe("open");

  // ② 不阻断入库:两 fact 均 approved 入库(facts 行 =2)。
  const pool = getNanoBrainPool();
  const factRows = await pool.query(`SELECT id FROM facts WHERE source_id = $1`, [source.id]);
  expect(factRows.rowCount).toBe(2);
  const subRows = await pool.query(
    `SELECT status FROM fact_submissions WHERE id IN ($1, $2)`,
    [fact1.submissionId, fact2.submissionId],
  );
  expect(subRows.rows.every((r: any) => r.status === "approved")).toBe(true);

  // ③ 重跑幂等:同一对再检测 → 冲突行数仍 =1(唯一约束防重复登记)。
  const reRegistered = await registerConflictsForFact(pool, fact2);
  expect(reRegistered).toBe(0);
  const afterRerun = await openConflicts(source.id);
  expect(afterRerun.length).toBe(1);
});

// ── AM-1518:裁决保留其一 → 弃方 valid_until 置位 → fact 路不召回 + status=resolved ─
test("test_am1518_conflict_resolution_syncs_retrieval", async () => {
  // 检索面同步验证走关键词路即可(valid_until 过滤对关键词/向量两路一致);
  // 卸掉 EMBEDDING_BASE_URL → 向量路整束降级为空(FR-171),测试确定且不等真嵌入。
  const savedEmbedBaseUrl = process.env.EMBEDDING_BASE_URL;
  delete process.env.EMBEDDING_BASE_URL;
  try {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `t4-1518-${token}` });
  const entity = `globex-${token}`;
  const metric = "员工数";
  const queryToken = `confquery${token}`;

  const kept = await approveFact(source.id, {
    entity_slug: entity,
    claim_metric: metric,
    claim_value: 8,
    claim_unit: "万",
    claim_period: "2024",
    fact: `${queryToken} 权威口径 A`,
  });
  const discarded = await approveFact(source.id, {
    entity_slug: entity,
    claim_metric: metric,
    claim_value: 12,
    claim_unit: "万",
    claim_period: "2024",
    fact: `${queryToken} 口径 B`,
  });

  // 队列可见性 + 裁决前查询召回双方 fact。
  const [conflict] = await openConflicts(source.id);
  expect(conflict).toBeTruthy();

  const before = await searchNanoBrain(admin, { query: queryToken, source_id: source.id });
  const beforeIds = new Set(before.results.map((r) => r.factId));
  expect(beforeIds.has(kept.id)).toBe(true);
  expect(beforeIds.has(discarded.id)).toBe(true);

  // 保留其一(kept)→ 弃方失效。
  const result = await resolveConflict(admin, {
    conflictId: conflict!.id,
    resolution: "resolve",
    keepFactId: kept.id,
    note: "保留权威口径 A",
  });
  expect(result.discardedFactId).toBe(discarded.id);
  expect(result.conflict.status).toBe("resolved");

  // 弃方 valid_until 已置为过去。
  const pool = getNanoBrainPool();
  const vu = await pool.query(`SELECT valid_until FROM facts WHERE id = $1`, [discarded.id]);
  expect(vu.rows[0]!.valid_until).not.toBeNull();

  // 检索面同步:同问查询召回不含失效方,保留方仍在。
  const after = await searchNanoBrain(admin, { query: queryToken, source_id: source.id });
  const afterIds = new Set(after.results.map((r) => r.factId));
  expect(afterIds.has(discarded.id)).toBe(false);
  expect(afterIds.has(kept.id)).toBe(true);

  // 裁决写 audit_logs 一行。
  const audits = await listAuditLogs(admin, { targetType: "fact_conflict", targetId: conflict!.id });
  expect(audits.length).toBe(1);
  expect(audits[0]!.action).toBe("fact_conflict.resolve");

  // dismissed(两口径都对)→ 双方仍召回、status=dismissed、检索面不变。
  const d1 = await approveFact(source.id, {
    entity_slug: `dual-${token}`,
    claim_metric: metric,
    claim_value: 3,
    claim_unit: "万",
    claim_period: "2024",
    fact: `dismiss${token} 口径甲`,
  });
  const d2 = await approveFact(source.id, {
    entity_slug: `dual-${token}`,
    claim_metric: metric,
    claim_value: 5,
    claim_unit: "万",
    claim_period: "2024",
    fact: `dismiss${token} 口径乙`,
  });
  const [dualConflict] = await listFactConflicts(admin, { sourceId: source.id, status: "open" });
  expect(dualConflict).toBeTruthy();
  const dismissed = await resolveConflict(admin, {
    conflictId: dualConflict!.id,
    resolution: "dismiss",
    note: "两口径都成立",
  });
  expect(dismissed.conflict.status).toBe("dismissed");
  const dualSearch = await searchNanoBrain(admin, { query: `dismiss${token}`, source_id: source.id });
  const dualIds = new Set(dualSearch.results.map((r) => r.factId));
  expect(dualIds.has(d1.id)).toBe(true);
  expect(dualIds.has(d2.id)).toBe(true);
  } finally {
    if (savedEmbedBaseUrl !== undefined) process.env.EMBEDDING_BASE_URL = savedEmbedBaseUrl;
  }
});

// ── AM-1519:dream sweep 兜底检出历史矛盾 fact(审核时未检)+ 重跑幂等 + 不误登记 ──
test("test_am1519_conflict_dream_sweep_backfills_history", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `t4-1519-${token}` });
  const entity = `initech-${token}`;
  const metric = "总资产";

  // 历史矛盾对(同实体同指标同期不同值,直接落 facts,绕过提交时检测)。
  const histA = await insertHistoricalFact(source.id, {
    entity_slug: entity,
    claim_metric: metric,
    claim_value: 8,
    claim_unit: "亿",
    claim_period: "2023",
  });
  const histB = await insertHistoricalFact(source.id, {
    entity_slug: entity,
    claim_metric: metric,
    claim_value: 12,
    claim_unit: "亿",
    claim_period: "2023",
  });
  // 非冲突对(不同期)→ sweep 不应误登记。
  await insertHistoricalFact(source.id, {
    entity_slug: entity,
    claim_metric: metric,
    claim_value: 20,
    claim_unit: "亿",
    claim_period: "2024",
  });

  // 提交时未检:sweep 前无 open 冲突。
  expect((await openConflicts(source.id)).length).toBe(0);

  // 运行 dream sweep 相位 → 兜底检出并登记。
  const swept = await sweepSourceFactConflicts(source.id);
  expect(swept.registered).toBe(1);
  const conflicts = await openConflicts(source.id);
  expect(conflicts.length).toBe(1);
  const involved = new Set([conflicts[0]!.factIdA, conflicts[0]!.factIdB]);
  expect(involved.has(histA)).toBe(true);
  expect(involved.has(histB)).toBe(true);

  // sweep 重跑幂等:冲突行数仍 =1,无新增登记。
  const sweptAgain = await sweepSourceFactConflicts(source.id);
  expect(sweptAgain.registered).toBe(0);
  expect((await openConflicts(source.id)).length).toBe(1);
});

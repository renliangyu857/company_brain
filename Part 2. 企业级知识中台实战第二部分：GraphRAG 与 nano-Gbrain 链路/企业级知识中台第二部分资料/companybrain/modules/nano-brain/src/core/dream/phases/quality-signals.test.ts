// 015 · T5 · 知识体系质量信号(AM-1520 · AC-9 · FR-398/399 · §7 质量指标定义表)
// 断言口径 = 五指标机械可算(手工构造已知孤页/链/分节/源文件 → 逐项公式复算命中)
//   + per-source(绝对值)+ 全库两级(delta 复算,污染无关)+ 空库 N/A 不除零 + 孤页率可下钻。
// 纯读聚合:真 postgres:5432,页/链/溯源/编译标记/冲突直插(专验质量聚合结构,不走别簇生产路径)。
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { randomUUID } from 'node:crypto';
import type { UserContext } from '@ff/contracts';
import { closeNanoBrainPool, getNanoBrainPool } from '../../../db';
import { migrateNanoBrainDatabase } from '../../../migrations';
import { createPublicSource } from '../../sources';
import { computeQualitySignals } from './quality-signals';

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx('admin-t5-quality', true);
const ACTOR = 'admin-t5-quality';

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

// ── 直插工具(绕过 embedding/审核应用门,专验质量聚合的读侧结构)──────────────────

async function insertPage(
  sourceId: string,
  slug: string,
  opts: { archived?: boolean; staleDaysAgo?: number } = {},
): Promise<string> {
  const id = randomUUID();
  // updated_at 显式回拨 staleDaysAgo 天(验条目新鲜度陈旧判定);archived → 不计入活跃条目。
  await getNanoBrainPool().query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by, updated_at, archived_at)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $7,
        now() - ($8::int * interval '1 day'),
        CASE WHEN $9::boolean THEN now() ELSE NULL END)`,
    [id, sourceId, slug, `Title ${slug}`, `# ${slug}\n\n正文`, `h-${id}`, ACTOR, opts.staleDaysAgo ?? 0, opts.archived ?? false],
  );
  return id;
}

async function insertLink(input: {
  sourceId: string;
  fromPageId: string;
  fromSlug: string;
  toSlug: string;
  linkType: string;
  origin: string;
}): Promise<void> {
  await getNanoBrainPool().query(
    `INSERT INTO links (id, source_id, from_page_id, from_slug, to_source_id, to_slug, link_type, origin, context, confidence, created_by)
     VALUES ($1, $2, $3, $4, NULL, $5, $6, $7, NULL, 0.9, $8)`,
    [randomUUID(), input.sourceId, input.fromPageId, input.fromSlug, input.toSlug, input.linkType, input.origin, ACTOR],
  );
}

async function suppressLink(sourceId: string, fromSlug: string, toSlug: string, linkType: string): Promise<void> {
  await getNanoBrainPool().query(
    `INSERT INTO link_suppressions (id, source_id, from_slug, to_slug, link_type, suppressed_by)
     VALUES ($1, $2, $3, $4, $5, $6)`,
    [randomUUID(), sourceId, fromSlug, toSlug, linkType, ACTOR],
  );
}

async function insertRawDocument(sourceId: string): Promise<string> {
  const id = randomUUID();
  await getNanoBrainPool().query(
    `INSERT INTO raw_documents (id, source_id, external_ref, title, content_type, raw_body, content_hash, byte_size, created_by)
     VALUES ($1, $2, $3, 'RawDoc', 'text/markdown', '原始正文', $4, 6, $5)`,
    [id, sourceId, `ext-${id}`, `h-${id}`, ACTOR],
  );
  return id;
}

async function insertRawChunk(sourceId: string, rawDocumentId: string): Promise<string> {
  const id = randomUUID();
  await getNanoBrainPool().query(
    `INSERT INTO raw_chunks (id, raw_document_id, source_id, chunk_index, char_start, char_end, chunk_text, content_hash)
     VALUES ($1, $2, $3, 0, 0, 4, '原始正文', $4)`,
    [id, rawDocumentId, sourceId, `h-${id}`],
  );
  return id;
}

async function insertProvenance(input: {
  sourceId: string;
  pageId: string;
  sectionId: string;
  rawDocumentId: string;
  rawChunkId: string | null;
}): Promise<void> {
  await getNanoBrainPool().query(
    `INSERT INTO page_provenance (id, page_id, source_id, section_id, raw_document_id, raw_chunk_id)
     VALUES ($1, $2, $3, $4, $5, $6)`,
    [randomUUID(), input.pageId, input.sourceId, input.sectionId, input.rawDocumentId, input.rawChunkId],
  );
}

async function markCompiled(sourceId: string, rawDocumentId: string, status: string): Promise<void> {
  await getNanoBrainPool().query(
    `INSERT INTO raw_document_compile_state (raw_document_id, source_id, compile_version, content_hash, status)
     VALUES ($1, $2, 'c.v1', $3, $4)`,
    [rawDocumentId, sourceId, `h-${rawDocumentId}`, status],
  );
}

// 直插两条 fact + 一条 open 冲突(验冲突数下钻队列引用)。
async function insertConflict(sourceId: string): Promise<string> {
  const factIds: string[] = [];
  for (const value of [8, 12]) {
    const submissionId = randomUUID();
    await getNanoBrainPool().query(
      `INSERT INTO fact_submissions (id, target_source_id, submitted_by, raw_claim, status)
       VALUES ($1, $2, $3, $4, 'approved')`,
      [submissionId, sourceId, ACTOR, `营收 ${value} 亿`],
    );
    const factId = randomUUID();
    await getNanoBrainPool().query(
      `INSERT INTO facts (id, source_id, submission_id, entity_slug, fact, kind, confidence, notability,
         claim_metric, claim_value, claim_unit, claim_period, approved_by, approved_at, retrievable)
       VALUES ($1, $2, $3, 'ff-holdings', $4, 'fact', 0.9, 'high', '营收', $5, '亿', '2024', $6, now(), true)`,
      [factId, sourceId, submissionId, `营收 ${value} 亿`, value, ACTOR],
    );
    factIds.push(factId);
  }
  const [a, b] = factIds[0] < factIds[1] ? [factIds[0], factIds[1]] : [factIds[1], factIds[0]];
  const conflictId = randomUUID();
  await getNanoBrainPool().query(
    `INSERT INTO fact_conflicts (id, source_id, entity_slug, claim_metric, claim_period, fact_id_a, fact_id_b, status)
     VALUES ($1, $2, 'ff-holdings', '营收', '2024', $3, $4, 'open')`,
    [conflictId, sourceId, a, b],
  );
  return conflictId;
}

test('test_am1520_quality_signals_five_metrics_per_source_and_global', async () => {
  // ── 全库快照(前):delta 复算基线,污染无关(sourceA 是两次快照间唯一新增数据)──────
  const globalBefore = await computeQualitySignals(admin);

  // ── 手工构造 sourceA:已知孤页/链/分节/源文件,五指标可逐项复算 ──────────────────
  const sourceA = await createPublicSource(admin, { name: `t1520-a-${randomUUID().slice(0, 8)}` });

  // 5 活跃条目(orphanB 陈旧 100 天)+ 1 归档(不计入活跃)。
  const p1 = await insertPage(sourceA.id, 'p1');
  const p2 = await insertPage(sourceA.id, 'p2');
  const p3 = await insertPage(sourceA.id, 'p3');
  const orphanA = await insertPage(sourceA.id, 'orphan-a');
  const orphanB = await insertPage(sourceA.id, 'orphan-b', { staleDaysAgo: 100 });
  await insertPage(sourceA.id, 'archived-x', { archived: true });

  // 链:manual p1→p2(有效)· auto p2→p3(有效)· suggested p1→p3(密度不计,但 origin 无关脱孤)
  //     · manual p3→ghost(dangling,密度不计)· auto p2→p1(本有效,但被 tombstone 排除)。
  await insertLink({ sourceId: sourceA.id, fromPageId: p1, fromSlug: 'p1', toSlug: 'p2', linkType: 'mentions', origin: 'manual' });
  await insertLink({ sourceId: sourceA.id, fromPageId: p2, fromSlug: 'p2', toSlug: 'p3', linkType: 'related', origin: 'auto' });
  await insertLink({ sourceId: sourceA.id, fromPageId: p1, fromSlug: 'p1', toSlug: 'p3', linkType: 'related', origin: 'suggested' });
  await insertLink({ sourceId: sourceA.id, fromPageId: p3, fromSlug: 'p3', toSlug: 'ghost', linkType: 'mentions', origin: 'manual' });
  await insertLink({ sourceId: sourceA.id, fromPageId: p2, fromSlug: 'p2', toSlug: 'p1', linkType: 'related', origin: 'auto' });
  await suppressLink(sourceA.id, 'p2', 'p1', 'related');

  // 溯源:总分节 3(p1/sec1、p1/sec2、p2/sec1),有锚点 2(p1/sec1、p2/sec1 锚到 raw_chunk)。
  const rdCompiledA = await insertRawDocument(sourceA.id);
  const rcA = await insertRawChunk(sourceA.id, rdCompiledA);
  await insertProvenance({ sourceId: sourceA.id, pageId: p1, sectionId: 'sec1', rawDocumentId: rdCompiledA, rawChunkId: rcA });
  await insertProvenance({ sourceId: sourceA.id, pageId: p1, sectionId: 'sec2', rawDocumentId: rdCompiledA, rawChunkId: null });
  await insertProvenance({ sourceId: sourceA.id, pageId: p2, sectionId: 'sec1', rawDocumentId: rdCompiledA, rawChunkId: rcA });

  // 编译:源文件总 3(rdCompiledA、rdCompiledB 已编译;rdUncompiled 未编译/失败),已编译 2。
  const rdCompiledB = await insertRawDocument(sourceA.id);
  const rdUncompiled = await insertRawDocument(sourceA.id);
  await markCompiled(sourceA.id, rdCompiledA, 'compiled');
  await markCompiled(sourceA.id, rdCompiledB, 'compiled');
  await markCompiled(sourceA.id, rdUncompiled, 'failed');

  // 冲突:一条 open 冲突(验下钻队列)。
  const conflictId = await insertConflict(sourceA.id);

  // ── ① per-source 五指标逐项公式复算命中 ──────────────────────────────────────
  const a = await computeQualitySignals(admin, sourceA.id);
  expect(a.scope).toEqual({ level: 'source', sourceId: sourceA.id });
  expect(a.activePages).toBe(5);

  // 孤页率 = 孤页数/活跃条目数 = 2/5(orphanA/orphanB 无任何链;p1/p2/p3 origin 无关有链脱孤)。
  expect(a.metrics.orphanRate.numerator).toBe(2);
  expect(a.metrics.orphanRate.denominator).toBe(5);
  expect(a.metrics.orphanRate.value).toBeCloseTo(0.4, 10);
  expect(a.metrics.orphanRate.status).toBe('ok');

  // 互链密度 = 有效互链/活跃条目 = 2/5(manual p1→p2 + auto p2→p3;suggested/dangling/tombstone 均排除)。
  expect(a.metrics.interlinkDensity.numerator).toBe(2);
  expect(a.metrics.interlinkDensity.denominator).toBe(5);
  expect(a.metrics.interlinkDensity.value).toBeCloseTo(0.4, 10);

  // 溯源覆盖率 = 有锚点分节/总分节 = 2/3。
  expect(a.metrics.provenanceCoverage.numerator).toBe(2);
  expect(a.metrics.provenanceCoverage.denominator).toBe(3);
  expect(a.metrics.provenanceCoverage.value).toBeCloseTo(2 / 3, 10);

  // 编译覆盖率 = 已编译/入库总 = 2/3。
  expect(a.metrics.compileCoverage.numerator).toBe(2);
  expect(a.metrics.compileCoverage.denominator).toBe(3);
  expect(a.metrics.compileCoverage.value).toBeCloseTo(2 / 3, 10);

  // 条目新鲜度 = 1 − 陈旧/活跃 = 1 − 1/5 = 0.8(仅 orphanB 陈旧 100 天 > 90 天默认阈值)。
  expect(a.metrics.freshness.numerator).toBe(4); // 新鲜条目数
  expect(a.metrics.freshness.denominator).toBe(5);
  expect(a.metrics.freshness.value).toBeCloseTo(0.8, 10);

  // ── ② 孤页率可下钻:清单条数 == 孤页数,且正是 orphanA/orphanB ─────────────────
  expect(a.drilldowns.orphanPages.length).toBe(a.metrics.orphanRate.numerator);
  const orphanSlugs = a.drilldowns.orphanPages.map((o) => o.slug).sort();
  expect(orphanSlugs).toEqual(['orphan-a', 'orphan-b']);
  const orphanIds = a.drilldowns.orphanPages.map((o) => o.id).sort();
  expect(orphanIds).toEqual([orphanA, orphanB].sort());

  // 冲突数可下钻:open 冲突队列暴露该冲突引用(双方 fact_id 记账)。
  expect(a.drilldowns.openConflicts.length).toBe(1);
  expect(a.drilldowns.openConflicts[0]!.id).toBe(conflictId);
  expect(a.drilldowns.openConflicts[0]!.factIdA).toBeTruthy();
  expect(a.drilldowns.openConflicts[0]!.factIdB).toBeTruthy();

  // ── ③ config 阈值驱动(非硬编码):放大 staleDays → 无陈旧条目 → 新鲜度=1 ──────────
  const aFreshWide = await computeQualitySignals(admin, sourceA.id, { staleDays: 100000 });
  expect(aFreshWide.metrics.freshness.numerator).toBe(5);
  expect(aFreshWide.metrics.freshness.value).toBeCloseTo(1, 10);

  // ── ④ 空库 N/A 不除零:空 source 五指标均 status='na' + value=null(非 0、非抛错)──────
  const sourceEmpty = await createPublicSource(admin, { name: `t1520-empty-${randomUUID().slice(0, 8)}` });
  const e = await computeQualitySignals(admin, sourceEmpty.id);
  expect(e.activePages).toBe(0);
  for (const key of ['orphanRate', 'interlinkDensity', 'provenanceCoverage', 'compileCoverage', 'freshness'] as const) {
    expect(e.metrics[key].status).toBe('na');
    expect(e.metrics[key].value).toBeNull();
    expect(e.metrics[key].denominator).toBe(0);
  }
  expect(e.drilldowns.orphanPages).toHaveLength(0);

  // ── ⑤ 全库两级:五指标 present + delta 复算命中(sourceA 贡献可加进全库聚合)──────────
  const globalAfter = await computeQualitySignals(admin);
  expect(globalAfter.scope).toEqual({ level: 'global' });
  for (const key of ['orphanRate', 'interlinkDensity', 'provenanceCoverage', 'compileCoverage', 'freshness'] as const) {
    expect(globalAfter.metrics[key]).toBeDefined();
  }
  // delta == sourceA 各指标分子/分母(空 source 贡献 0,不影响);全库聚合天然可加。
  expect(globalAfter.metrics.orphanRate.denominator - globalBefore.metrics.orphanRate.denominator).toBe(5);
  expect(globalAfter.metrics.orphanRate.numerator - globalBefore.metrics.orphanRate.numerator).toBe(2);
  expect(globalAfter.metrics.interlinkDensity.numerator - globalBefore.metrics.interlinkDensity.numerator).toBe(2);
  expect(globalAfter.metrics.provenanceCoverage.denominator - globalBefore.metrics.provenanceCoverage.denominator).toBe(3);
  expect(globalAfter.metrics.provenanceCoverage.numerator - globalBefore.metrics.provenanceCoverage.numerator).toBe(2);
  expect(globalAfter.metrics.compileCoverage.denominator - globalBefore.metrics.compileCoverage.denominator).toBe(3);
  expect(globalAfter.metrics.compileCoverage.numerator - globalBefore.metrics.compileCoverage.numerator).toBe(2);
  expect(globalAfter.metrics.freshness.numerator - globalBefore.metrics.freshness.numerator).toBe(4);
  // 全库冲突下钻含 sourceA 的 open 冲突。
  expect(globalAfter.drilldowns.openConflicts.some((c) => c.id === conflictId)).toBe(true);
});

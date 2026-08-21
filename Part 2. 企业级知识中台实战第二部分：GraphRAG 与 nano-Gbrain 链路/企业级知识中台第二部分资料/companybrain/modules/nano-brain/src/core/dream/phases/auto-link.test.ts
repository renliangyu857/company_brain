// 015 · T1 · 自动语义互链发现:两路信号批量织网 + 降级不连坐(AM-1503)· 置信分级三态(AM-1504)
//   · tombstone 防复活(AM-1505)· 孤页治理闭环(AM-1506)· 重跑发现幂等(AM-1508)。
// 断言口径 = links.origin 值 + link_type 两路命中 + graphQuery 邻域含/不含 + tombstone 命中行数
//   + 孤页率前后 delta + 边数不翻倍。embedding 相似 patch 化(接口层确定性向量),真 postgres:5432。
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { randomUUID } from 'node:crypto';
import type { UserContext } from '@ff/contracts';
import { closeNanoBrainPool, getNanoBrainPool } from '../../../db';
import { migrateNanoBrainDatabase } from '../../../migrations';
import {
  graphNeighborhoodContains,
  listLinkSuggestions,
  suppressLink,
  type DiscoveryPage,
  type RepresentativeEmbedder,
} from '../../auto-link';
import { createPublicSource } from '../../sources';
import type { DreamPhaseHandlerContext } from '../runner';
import { runAutoLinkPhase } from './auto-link';

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx('admin-autolink-t1', true);

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

async function insertPage(sourceId: string, slug: string, title: string, body: string): Promise<string> {
  const id = randomUUID();
  await getNanoBrainPool().query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by)
     VALUES ($1, $2, $3, $4, $5, $6, 'admin-autolink-t1', 'admin-autolink-t1')`,
    [id, sourceId, slug, title, body, `h-${id}`],
  );
  return id;
}

// 确定性代表向量:按 slug 返回预置向量(patch embedding 接口层,相似度可精确控制)。
function staticEmbedder(vectors: Record<string, number[]>): RepresentativeEmbedder {
  return async (pages: DiscoveryPage[]) => {
    const map = new Map<string, number[]>();
    for (const page of pages) {
      const v = vectors[page.slug];
      if (v) map.set(page.slug, v);
    }
    return map;
  };
}

const brokenEmbedder: RepresentativeEmbedder = async () => {
  throw new Error('embedding 服务不可达（注入降级）');
};

function phaseCtx(sourceId: string): DreamPhaseHandlerContext {
  return {
    runId: randomUUID(),
    target: { type: 'public_source', sourceId },
    phase: 'auto_link',
    dryRun: false,
    actor: { type: 'admin', user: admin },
    source: null,
  };
}

async function linkCount(sourceId: string, where = '', params: unknown[] = []): Promise<number> {
  const res = await getNanoBrainPool().query(
    `SELECT count(*)::int AS c FROM links WHERE source_id = $1 ${where}`,
    [sourceId, ...params],
  );
  return Number(res.rows[0]!.c);
}

test('test_am1503_auto_link_discovery_two_signals_batch', async () => {
  // ≥5 份同 source、正文零 [[]]、主题相关条目;body 互相精确提及标题 → mentions 路;向量相似 → related 路。
  const source = await createPublicSource(admin, { name: `t1503-${randomUUID().slice(0, 8)}` });
  const topics = ['alpha topic', 'beta topic', 'gamma topic', 'delta topic', 'epsilon topic'];
  const slugs = ['alpha', 'beta', 'gamma', 'delta', 'epsilon'];
  for (let i = 0; i < slugs.length; i += 1) {
    const next = topics[(i + 1) % topics.length]!; // body 精确提及下一条标题(零 [[]])。
    await insertPage(source.id, slugs[i]!, topics[i]!, `本节讨论 ${next} 的要点与背景。`);
  }
  // 全部向量相同 → 两两相似 1.0 ≥ high → related auto。
  const vectors: Record<string, number[]> = {};
  for (const s of slugs) vectors[s] = [1, 0, 0];

  const res = await runAutoLinkPhase(phaseCtx(source.id), { embedder: staticEmbedder(vectors) });
  const d = res.details as any;
  expect(res.status).not.toBe('failed');
  expect(d.autoCount).toBeGreaterThan(0);
  // mentions 路命中 ≥1、related 路命中 ≥1。
  expect(await linkCount(source.id, `AND link_type = 'mentions'`)).toBeGreaterThanOrEqual(1);
  expect(await linkCount(source.id, `AND link_type = 'related'`)).toBeGreaterThanOrEqual(1);
  // 有效互链边数 ≥ 条目数(declared ≥5)。
  expect(await linkCount(source.id)).toBeGreaterThanOrEqual(slugs.length);

  // ── 降级不连坐:embedding 不可用 → mentions 仍织、related 降级为空、相位不整体失败、边数>0。──
  const degSource = await createPublicSource(admin, { name: `t1503d-${randomUUID().slice(0, 8)}` });
  for (let i = 0; i < slugs.length; i += 1) {
    const next = topics[(i + 1) % topics.length]!;
    await insertPage(degSource.id, slugs[i]!, topics[i]!, `本节讨论 ${next} 的要点与背景。`);
  }
  const degRes = await runAutoLinkPhase(phaseCtx(degSource.id), { embedder: brokenEmbedder });
  const dd = degRes.details as any;
  expect(degRes.status).not.toBe('failed');
  expect(dd.embeddingDegraded).toBe(true);
  expect(dd.relatedCreated).toBe(0); // related 路降级为空。
  expect(await linkCount(degSource.id, `AND link_type = 'mentions'`)).toBeGreaterThan(0); // mentions 仍织。
  expect(await linkCount(degSource.id)).toBeGreaterThan(0); // 织网边数非零。
});

test('test_am1504_confidence_tiers_auto_vs_suggested', async () => {
  // graphQuery 按 slug 全局匹配:per-run token 唯一化 slug,隔离持久库残留。
  const tok = randomUUID().slice(0, 8);
  const A = `aaa-${tok}`;
  const B = `bbb-${tok}`;
  const C = `ccc-${tok}`;
  const D = `ddd-${tok}`;
  const source = await createPublicSource(admin, { name: `t1504-${randomUUID().slice(0, 8)}` });
  // 正文无互相提及(隔离 mentions 路),只走 related 嵌入相似分级。
  await insertPage(source.id, A, A, '内容一，独立叙述。');
  await insertPage(source.id, B, B, '内容二，独立叙述。');
  await insertPage(source.id, C, C, '内容三，独立叙述。');
  await insertPage(source.id, D, D, '内容四，独立叙述。');
  // 精心构造(单位向量,正交基):cos(A,B)=0.90 高、cos(A,C)=0.75 中、cos(A,D)=0.50 低;
  //   其余两两 < 0.70,只余 A-B(auto)/ A-C(suggested)。
  const vectors: Record<string, number[]> = {
    [A]: [1, 0, 0, 0],
    [B]: [0.9, Math.sqrt(0.19), 0, 0],
    [C]: [0.75, 0, Math.sqrt(0.4375), 0],
    [D]: [0.5, 0, 0, Math.sqrt(0.75)],
  };
  await runAutoLinkPhase(phaseCtx(source.id), { embedder: staticEmbedder(vectors) });

  const originOf = async (from: string, to: string): Promise<string | null> => {
    const r = await getNanoBrainPool().query(
      `SELECT origin FROM links WHERE source_id = $1 AND from_slug = $2 AND to_slug = $3 AND link_type = 'related'`,
      [source.id, from, to],
    );
    return r.rows[0]?.origin ?? null;
  };

  // 高置信 → auto 且参与 graphQuery 邻域。
  expect(await originOf(A, B)).toBe('auto');
  expect(await graphNeighborhoodContains(admin, { rootSlug: A, toSlug: B, linkType: 'related' })).toBe(true);
  // 低置信 → suggested 且不参与 graphQuery 邻域(只进建议流)。
  expect(await originOf(A, C)).toBe('suggested');
  expect(await graphNeighborhoodContains(admin, { rootSlug: A, toSlug: C, linkType: 'related' })).toBe(false);
  const suggestions = await listLinkSuggestions(admin, { sourceId: source.id });
  expect(suggestions.some((s) => s.fromSlug === A && s.toSlug === C)).toBe(true);
  // < LOW 阈值 → 不建候选。
  expect(await originOf(A, D)).toBeNull();

  // 阈值 = config 参数(非硬编码):高阈值降到 0.70 → 同样 0.75 相似升为 auto(分级结果可观察变化)。
  const source2 = await createPublicSource(admin, { name: `t1504b-${randomUUID().slice(0, 8)}` });
  const A2 = `aaa2-${tok}`;
  const C2 = `ccc2-${tok}`;
  await insertPage(source2.id, A2, A2, '内容一，独立叙述。');
  await insertPage(source2.id, C2, C2, '内容三，独立叙述。');
  await runAutoLinkPhase(phaseCtx(source2.id), {
    embedder: staticEmbedder({ [A2]: [1, 0, 0, 0], [C2]: [0.75, 0, Math.sqrt(0.4375), 0] }),
    thresholds: { high: 0.7, low: 0.6 },
  });
  const r2 = await getNanoBrainPool().query(
    `SELECT origin FROM links WHERE source_id = $1 AND from_slug = $2 AND to_slug = $3 AND link_type = 'related'`,
    [source2.id, A2, C2],
  );
  expect(r2.rows[0]?.origin).toBe('auto');
});

test('test_am1505_tombstone_suppresses_rediscovery', async () => {
  const source = await createPublicSource(admin, { name: `t1505-${randomUUID().slice(0, 8)}` });
  const slugs = ['one', 'three', 'two'];
  for (const s of slugs) await insertPage(source.id, s, s, `内容 ${s}。`);
  const vectors: Record<string, number[]> = { one: [1, 0, 0], two: [1, 0, 0], three: [1, 0, 0] };

  // 首轮发现:全相似 → auto related 边(canonical from=较小 slug):one→three / one→two / three→two。
  await runAutoLinkPhase(phaseCtx(source.id), { embedder: staticEmbedder(vectors) });
  expect(await linkCount(source.id, `AND from_slug = 'one' AND to_slug = 'two' AND link_type = 'related'`)).toBe(1);

  // 删一条 auto 链 → 写 tombstone;重跑发现 → 被压制边行数 = 0(不复活)。
  await suppressLink(admin, { sourceId: source.id, fromSlug: 'one', toSlug: 'two', linkType: 'related' });
  await runAutoLinkPhase(phaseCtx(source.id), { embedder: staticEmbedder(vectors) });
  expect(await linkCount(source.id, `AND from_slug = 'one' AND to_slug = 'two' AND link_type = 'related'`)).toBe(0);

  // 手写链(manual)不受 tombstone 约束:同四元组有 tombstone 也照常存在,不被误杀。
  await getNanoBrainPool().query(
    `INSERT INTO links (id, source_id, from_page_id, from_slug, to_source_id, to_slug, link_type, origin, context, confidence, created_by)
     SELECT $1, $2, p.id, 'three', NULL, 'one', 'mentions', 'manual', '手写', 1, 'editor'
     FROM pages p WHERE p.source_id = $2 AND p.slug = 'three'`,
    [randomUUID(), source.id],
  );
  await getNanoBrainPool().query(
    `INSERT INTO link_suppressions (id, source_id, from_slug, to_slug, link_type, suppressed_by)
     VALUES ($1, $2, 'three', 'one', 'mentions', 'admin') ON CONFLICT DO NOTHING`,
    [randomUUID(), source.id],
  );
  await runAutoLinkPhase(phaseCtx(source.id), { embedder: staticEmbedder(vectors) });
  const manual = await getNanoBrainPool().query(
    `SELECT origin FROM links WHERE source_id = $1 AND from_slug = 'three' AND to_slug = 'one' AND link_type = 'mentions'`,
    [source.id],
  );
  expect(manual.rows.length).toBe(1);
  expect(manual.rows[0]!.origin).toBe('manual');
});

test('test_am1506_orphan_governance_dedupe_and_rate', async () => {
  const source = await createPublicSource(admin, { name: `t1506-${randomUUID().slice(0, 8)}` });
  // 3 条聚类条目(高相似,auto 脱孤)+ 1 条孤立页(正交向量,残余孤页 → suggested 兜底)。
  for (const s of ['c-one', 'c-two', 'c-three']) await insertPage(source.id, s, s, `聚类内容 ${s}。`);
  await insertPage(source.id, 'iso', 'iso', '孤立内容，与他页无关。');
  const vectors: Record<string, number[]> = {
    'c-one': [1, 0, 0],
    'c-two': [1, 0, 0],
    'c-three': [1, 0, 0],
    iso: [0, 1, 0], // 与聚类 cos=0 < low → 无 related 边 → 残余孤页。
  };

  const res = await runAutoLinkPhase(phaseCtx(source.id), { embedder: staticEmbedder(vectors) });
  const d = res.details as any;
  // 孤页率前后对比:发现前全孤(4)→ 发现后下降(delta>0)。
  expect(d.orphanBefore).toBe(4);
  expect(d.orphanAfter).toBeLessThan(d.orphanBefore);
  // auto 链使聚类页脱孤(origin 无关):c-one 有链 → 非孤页。
  expect(await linkCount(source.id, `AND (from_slug = 'c-one' OR to_slug = 'c-one')`)).toBeGreaterThanOrEqual(1);
  // 残余孤页有 suggested 兜底候选(候选数 ≥1),命中依据标 orphan_rescue。
  expect(d.residualOrphans).toBeGreaterThanOrEqual(1);
  expect(d.rescueCreated).toBeGreaterThanOrEqual(1);
  const suggestions = await listLinkSuggestions(admin, { sourceId: source.id });
  expect(suggestions.some((s) => s.fromSlug === 'iso' && (s.context ?? '').includes('orphan_rescue'))).toBe(true);
});

test('test_am1508_rediscovery_idempotent_no_edge_doubling', async () => {
  const source = await createPublicSource(admin, { name: `t1508-${randomUUID().slice(0, 8)}` });
  const topics = ['red note', 'blue note', 'green note'];
  const slugs = ['red', 'blue', 'green'];
  for (let i = 0; i < slugs.length; i += 1) {
    await insertPage(source.id, slugs[i]!, topics[i]!, `参见 ${topics[(i + 1) % topics.length]} 的说明。`);
  }
  const vectors: Record<string, number[]> = { red: [1, 0, 0], blue: [1, 0, 0], green: [1, 0, 0] };

  const r1 = (await runAutoLinkPhase(phaseCtx(source.id), { embedder: staticEmbedder(vectors) })).details as any;
  const count1 = await linkCount(source.id);
  const r2 = (await runAutoLinkPhase(phaseCtx(source.id), { embedder: staticEmbedder(vectors) })).details as any;
  const count2 = await linkCount(source.id);

  // 第二次发现边数 == 第一次(无翻倍)。
  expect(count2).toBe(count1);
  expect(r2.edgeCount).toBe(r1.edgeCount);
  // 同四元组边行数恒 =1(唯一约束 ON CONFLICT DO UPDATE)。
  const dup = await getNanoBrainPool().query(
    `SELECT count(*)::int AS c FROM (
       SELECT 1 FROM links WHERE source_id = $1
       GROUP BY source_id, from_slug, to_slug, link_type HAVING count(*) > 1
     ) t`,
    [source.id],
  );
  expect(Number(dup.rows[0]!.c)).toBe(0);
});

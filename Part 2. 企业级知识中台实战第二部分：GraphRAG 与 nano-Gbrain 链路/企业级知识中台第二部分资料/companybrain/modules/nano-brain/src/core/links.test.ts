// 015 · T1 · 手写链与机器链分治(AM-1502)+ 补链建议流读写契约(AM-1507)。
// 断言口径 = links.origin 值 + graphQuery 邻域是否含之 + link_suppressions 行 + audit_logs 行 + 鉴权。
// 真 postgres:5432,页/链直插(绕过 embedding 应用门,专验链治理结构)。
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { randomUUID } from 'node:crypto';
import type { UserContext } from '@ff/contracts';
import { closeNanoBrainPool, getNanoBrainPool } from '../db';
import { migrateNanoBrainDatabase } from '../migrations';
import {
  acceptLinkSuggestion,
  discoverAutoLinks,
  graphNeighborhoodContains,
  listLinkSuggestions,
  rejectLinkSuggestion,
} from './auto-link';
import { listAuditLogs } from './audit';
import { listFactConflicts, registerConflictsForFact } from './fact-conflicts';
import { replacePageLinks } from './links';
import { listPageVersions } from './page-versions';
import { searchNanoBrain } from './search';
import { createPublicSource } from './sources';

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx('admin-links-t1', true);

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
     VALUES ($1, $2, $3, $4, $5, $6, 'admin-links-t1', 'admin-links-t1')`,
    [id, sourceId, slug, title, body, `h-${id}`],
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
  confidence?: number;
  context?: string | null;
}): Promise<void> {
  await getNanoBrainPool().query(
    `INSERT INTO links (id, source_id, from_page_id, from_slug, to_source_id, to_slug, link_type, origin, context, confidence, created_by)
     VALUES ($1, $2, $3, $4, NULL, $5, $6, $7, $8, $9, 'admin-links-t1')`,
    [
      randomUUID(),
      input.sourceId,
      input.fromPageId,
      input.fromSlug,
      input.toSlug,
      input.linkType,
      input.origin,
      input.context ?? null,
      input.confidence ?? 0.75,
    ],
  );
}

test('test_am1502_replace_page_links_deletes_manual_only', async () => {
  const source = await createPublicSource(admin, { name: `t1502-${randomUUID().slice(0, 8)}` });
  const pageId = await insertPage(source.id, 'doc-a', 'Doc A', '# Doc A\n\n旧正文\n');

  // 预置同 from_page_id 下:manual + auto + suggested 三条链(不同 to_slug)。
  await insertLink({ sourceId: source.id, fromPageId: pageId, fromSlug: 'doc-a', toSlug: 'old-manual', linkType: 'mentions', origin: 'manual', confidence: 1 });
  await insertLink({ sourceId: source.id, fromPageId: pageId, fromSlug: 'doc-a', toSlug: 'auto-target', linkType: 'related', origin: 'auto', confidence: 0.9 });
  await insertLink({ sourceId: source.id, fromPageId: pageId, fromSlug: 'doc-a', toSlug: 'sugg-target', linkType: 'related', origin: 'suggested', confidence: 0.75 });

  // 编辑条目正文重抽手写链(新正文含不同 [[wikilink]])。
  const client = await getNanoBrainPool().connect();
  try {
    await replacePageLinks(client, {
      pageId,
      sourceId: source.id,
      fromSlug: 'doc-a',
      body: '# Doc A\n\n参见 [[new-manual]] 内容\n',
      createdBy: 'editor-x',
    });
  } finally {
    client.release();
  }

  const rows = (
    await getNanoBrainPool().query(
      `SELECT to_slug, link_type, origin, confidence FROM links WHERE from_page_id = $1 ORDER BY origin, to_slug`,
      [pageId],
    )
  ).rows as Array<{ to_slug: string; link_type: string; origin: string; confidence: string }>;

  // auto 链与 suggested 链原样存活(未被清)。
  expect(rows.filter((r) => r.origin === 'auto' && r.to_slug === 'auto-target').length).toBe(1);
  expect(rows.filter((r) => r.origin === 'suggested' && r.to_slug === 'sugg-target').length).toBe(1);
  // 旧 manual 被替换:old-manual 消失,new-manual 出现,origin=manual confidence=1.0。
  expect(rows.filter((r) => r.origin === 'manual' && r.to_slug === 'old-manual').length).toBe(0);
  const newManual = rows.filter((r) => r.origin === 'manual' && r.to_slug === 'new-manual');
  expect(newManual.length).toBe(1);
  expect(Number(newManual[0]!.confidence)).toBe(1);
});

test('test_am1507_suggestion_flow_accept_reject_audit', async () => {
  // graphQuery 按 slug 全局匹配(跨 source):用 per-run token 唯一化 slug,隔离持久库中他测/前次残留。
  const tok = randomUUID().slice(0, 8);
  const a = `entry-a-${tok}`;
  const b = `entry-b-${tok}`;
  const c = `entry-c-${tok}`;
  const source = await createPublicSource(admin, { name: `t1507-${randomUUID().slice(0, 8)}` });
  const pageId = await insertPage(source.id, a, 'Entry A', '# Entry A\n\n正文\n');

  // 两条 suggested 候选:accept 一条、reject 一条。
  await insertLink({ sourceId: source.id, fromPageId: pageId, fromSlug: a, toSlug: b, linkType: 'related', origin: 'suggested', confidence: 0.78, context: 'related:sim=0.78' });
  await insertLink({ sourceId: source.id, fromPageId: pageId, fromSlug: a, toSlug: c, linkType: 'related', origin: 'suggested', confidence: 0.73, context: 'related:sim=0.73' });

  // ① list:返回 suggested 候选(带依据 context)。
  const before = await listLinkSuggestions(admin, { sourceId: source.id });
  expect(before.length).toBe(2);
  const bSug = before.find((s) => s.toSlug === b);
  expect(bSug).toBeTruthy();
  expect(bSug!.context).toContain('sim=');

  // accept 前:suggested 不参与 graphQuery 检索邻域。
  expect(await graphNeighborhoodContains(admin, { rootSlug: a, toSlug: b, linkType: 'related' })).toBe(false);

  // ② accept:origin suggested → auto,accept 后参与检索邻域。
  const accepted = await acceptLinkSuggestion(admin, { sourceId: source.id, fromSlug: a, toSlug: b, linkType: 'related' });
  expect(accepted.origin).toBe('auto');
  expect(await graphNeighborhoodContains(admin, { rootSlug: a, toSlug: b, linkType: 'related' })).toBe(true);

  // ③ reject:删除该链 + 写 link_suppressions tombstone(+1)。
  const suppBefore = Number(
    (await getNanoBrainPool().query(`SELECT count(*)::int AS c FROM link_suppressions WHERE source_id = $1`, [source.id])).rows[0]!.c,
  );
  const rejected = await rejectLinkSuggestion(admin, { sourceId: source.id, fromSlug: a, toSlug: c, linkType: 'related' });
  expect(rejected.deleted).toBe(1);
  const suppAfter = Number(
    (await getNanoBrainPool().query(`SELECT count(*)::int AS c FROM link_suppressions WHERE source_id = $1`, [source.id])).rows[0]!.c,
  );
  expect(suppAfter).toBe(suppBefore + 1);
  // reject 后该链已删。
  const remaining = await listLinkSuggestions(admin, { sourceId: source.id });
  expect(remaining.find((s) => s.toSlug === c)).toBeUndefined();

  // ④ accept/reject 各写 audit_logs 一行。
  const accepts = await listAuditLogs(admin, { action: 'link_suggestion.accept', targetType: 'link' });
  const rejects = await listAuditLogs(admin, { action: 'link_suggestion.reject', targetType: 'link' });
  expect(accepts.filter((x) => x.targetId.startsWith(`${source.id}:${a}->${b}`)).length).toBe(1);
  expect(rejects.filter((x) => x.targetId.startsWith(`${source.id}:${a}->${c}`)).length).toBe(1);

  // 鉴权:非授权用户对他人私有 source 建议流 list 返回不含该候选(拒绝访问)。
  const privId = randomUUID();
  const ownerId = `owner-${randomUUID().slice(0, 6)}`;
  await getNanoBrainPool().query(
    `INSERT INTO sources (id, name, kind, owner_user_id, created_by) VALUES ($1, $2, 'private', $3, $3)`,
    [privId, `t1507p-${randomUUID().slice(0, 8)}`, ownerId],
  );
  const privPage = await insertPage(privId, 'priv-a', 'Priv A', '# Priv A\n');
  await insertLink({ sourceId: privId, fromPageId: privPage, fromSlug: 'priv-a', toSlug: 'priv-b', linkType: 'related', origin: 'suggested' });
  await expect(listLinkSuggestions(ctx('intruder-x', false), { sourceId: privId })).rejects.toThrow();
});

// ─────────────────────────────────────────────────────────────────────────
// 015 · T6 · 权限横切收口(AM-1521):015 新写/读面越权 = 拒绝 / 不可见 / 不跨 source。
//   贯穿 T1(自动互链/建议流)·T3(版本历史)·T4(冲突队列)·004/008(条目问答检索面)。
//   逐面负向:构造 A/B 两 source(不同 owner)+ 越权用户,断越权 → 拒绝/不可见/不跨 source。
// ─────────────────────────────────────────────────────────────────────────

async function insertPrivateSource(ownerId: string, tag: string): Promise<string> {
  const id = randomUUID();
  await getNanoBrainPool().query(
    `INSERT INTO sources (id, name, kind, owner_user_id, created_by) VALUES ($1, $2, 'private', $3, $3)`,
    [id, `am1521-${tag}-${randomUUID().slice(0, 8)}`, ownerId],
  );
  return id;
}

// 私有 source 内直插一个 chunk(带占位 embedding,关键词路即可召回),供"越权 ask citations 不含私有 chunk"断言。
async function insertChunk(sourceId: string, pageId: string, slug: string, keyword: string): Promise<string> {
  const chunkId = randomUUID();
  await getNanoBrainPool().query(
    `INSERT INTO chunks (id, page_id, source_id, slug, chunk_index, chunk_text, content_hash, embedding, embedding_model)
     VALUES ($1, $2, $3, $4, 0, $5, $6, $7::vector, 'test-model')`,
    [chunkId, pageId, sourceId, slug, `${keyword} 私有正文片段`, `chash-${chunkId}`, '[0.1,0.2,0.3,0.4]'],
  );
  return chunkId;
}

// 私有 source 内直插一个 approved fact(带前置 submission,满足 facts.submission_id NOT NULL FK),供构造冲突队列。
async function insertFactRow(
  sourceId: string,
  claim: { entitySlug: string; claimMetric: string; claimValue: number; claimUnit: string; claimPeriod: string; fact: string },
): Promise<string> {
  const pool = getNanoBrainPool();
  const submissionId = randomUUID();
  await pool.query(
    `INSERT INTO fact_submissions (id, target_source_id, submitted_by, raw_claim) VALUES ($1, $2, 'am1521-sub', $3)`,
    [submissionId, sourceId, claim.fact],
  );
  const factId = randomUUID();
  await pool.query(
    `INSERT INTO facts (id, source_id, submission_id, entity_slug, fact, kind, confidence, notability,
       claim_metric, claim_value, claim_unit, claim_period, approved_by, approved_at)
     VALUES ($1, $2, $3, $4, $5, 'fact', 0.9, 'high', $6, $7, $8, $9, 'am1521-approver', now())`,
    [factId, sourceId, submissionId, claim.entitySlug, claim.fact, claim.claimMetric, claim.claimValue, claim.claimUnit, claim.claimPeriod],
  );
  return factId;
}

test('test_am1521_network_permission_negatives_no_cross_source', async () => {
  const tok = randomUUID().slice(0, 8);
  const ownerA = `ownerA-${tok}`;
  const ownerP = `ownerP-${tok}`;
  const intruder = ctx(`intruder-${tok}`, false);
  const owner = ctx(ownerP, false); // 私有受害 source 的合法 owner(非 admin)

  // ask 路涉及 embedding 向量路:本环境卸掉 EMBEDDING_BASE_URL 强制向量路即时降级(关键词路照常),
  //   保证测试快且确定(权限过滤在两路的 SQL 谓词一致)。finally 复原。
  const savedBaseUrl = process.env.EMBEDDING_BASE_URL;
  delete process.env.EMBEDDING_BASE_URL;
  try {
    // ── 面①:自动互链不跨 source(私有 A + 公共 B,语义相似 → 发现相位不建跨 source 边)──
    const srcAPriv = await insertPrivateSource(ownerA, 'A');
    const srcBPub = await createPublicSource(admin, { name: `am1521-B-${tok}` });
    const bSlug = `bshared-${tok}`;
    const bTitle = `共享标题 ${tok}`;
    await insertPage(srcBPub.id, bSlug, bTitle, `# ${bTitle}\n\nB 私有于 B,不属于 A。\n`);

    // A 的两条页:a1 正文里显式提及 a2 标题(证明同 source 内发现是活的)+ 显式提及 B 的标题(应被无视,不跨 source)。
    const a1Slug = `a1-${tok}`;
    const a2Slug = `a2-${tok}`;
    const a2Title = `A二号条目 ${tok}`;
    const a1 = { id: await insertPage(srcAPriv, a1Slug, `A一号条目 ${tok}`, `正文提及 ${a2Title} 以及 ${bTitle}`), slug: a1Slug, title: `A一号条目 ${tok}`, body: `正文提及 ${a2Title} 以及 ${bTitle}` };
    const a2 = { id: await insertPage(srcAPriv, a2Slug, a2Title, `# ${a2Title}\n`), slug: a2Slug, title: a2Title, body: `# ${a2Title}\n` };

    const client = await getNanoBrainPool().connect();
    try {
      // 发现相位只接收 A 自己的 pages(API 即 source 域内)——即便正文提及 B 标题也无法织出跨 source 边。
      await discoverAutoLinks(client, { sourceId: srcAPriv, pages: [a1, a2] });
    } finally {
      client.release();
    }

    // declared:跨 source 自动互链边数=0(A 的 source 无指向 B 独有 slug 的自动/建议边)。
    const crossEdges = await getNanoBrainPool().query(
      `SELECT count(*)::int AS c FROM links WHERE source_id = $1 AND to_slug = $2`,
      [srcAPriv, bSlug],
    );
    expect(Number(crossEdges.rows[0]!.c)).toBe(0);
    // 且发现相位在 A 内确实是活的(a1→a2 的 mentions auto 边存在)——证明上面的 0 不是"整个发现没跑"的假绿。
    const intraEdges = await getNanoBrainPool().query(
      `SELECT count(*)::int AS c FROM links WHERE source_id = $1 AND from_slug = $2 AND to_slug = $3 AND origin = 'auto'`,
      [srcAPriv, a1Slug, a2Slug],
    );
    expect(Number(intraEdges.rows[0]!.c)).toBeGreaterThanOrEqual(1);

    // 受害私有 source(他人私有),下列②③④面均以 intruder 越权访问它。
    const victim = await insertPrivateSource(ownerP, 'V');

    // ── 面②:条目内追问越权 → 答案/citations 不含该私有条目(权限过滤,退化不泄漏)──
    const askKeyword = `askkw${tok}`;
    const vPageId = await insertPage(victim, `vdoc-${tok}`, `受害条目 ${tok}`, `# 受害条目\n\n${askKeyword} 敏感正文\n`);
    const vChunkId = await insertChunk(victim, vPageId, `vdoc-${tok}`, askKeyword);

    // 条目内追问 = searchNanoBrain 带 entry_slug(T2 新读面 /nano/ask 的底座)。
    const intruderAsk = await searchNanoBrain(intruder, { query: askKeyword, entry_slug: `vdoc-${tok}` });
    // declared:越权用户对私有条目 ask citations 含私有 chunk 数=0。
    expect(intruderAsk.results.filter((c) => c.sourceId === victim).length).toBe(0);
    expect(intruderAsk.results.filter((c) => c.chunkId === vChunkId).length).toBe(0);
    // 对照:owner 本人条目内追问能召回该私有 chunk(证明该 chunk 真实可召回,越权=0 不是"根本没数据"的假绿)。
    const ownerAsk = await searchNanoBrain(owner, { query: askKeyword, entry_slug: `vdoc-${tok}` });
    expect(ownerAsk.results.filter((c) => c.chunkId === vChunkId).length).toBeGreaterThanOrEqual(1);

    // ── 面③a:建议流越权 → list 他人私有 source 的 suggested 候选被拒(不可见)──
    await insertLink({ sourceId: victim, fromPageId: vPageId, fromSlug: `vdoc-${tok}`, toSlug: `vdoc2-${tok}`, linkType: 'related', origin: 'suggested' });
    await expect(listLinkSuggestions(intruder, { sourceId: victim })).rejects.toThrow();
    // 对照:owner 可见该候选。
    const ownerSugs = await listLinkSuggestions(owner, { sourceId: victim });
    expect(ownerSugs.some((s) => s.toSlug === `vdoc2-${tok}`)).toBe(true);

    // ── 面③b:冲突队列越权 → list 他人私有 source 的 open 冲突不含之(过滤为空,非泄漏)──
    const factA = await insertFactRow(victim, { entitySlug: `ent-${tok}`, claimMetric: '营收', claimValue: 8, claimUnit: '亿', claimPeriod: '2024', fact: `事实A ${tok}` });
    const factB = await insertFactRow(victim, { entitySlug: `ent-${tok}`, claimMetric: '营收', claimValue: 12, claimUnit: '亿', claimPeriod: '2024', fact: `事实B ${tok}` });
    const registered = await registerConflictsForFact(getNanoBrainPool(), {
      id: factB,
      entitySlug: `ent-${tok}`,
      claimMetric: '营收',
      claimValue: 12,
      claimUnit: '亿',
      claimPeriod: '2024',
    });
    expect(registered).toBeGreaterThanOrEqual(1);
    // declared:越权 list 冲突队列含他人私有条目数=0。
    const intruderConflicts = await listFactConflicts(intruder, { sourceId: victim, status: 'open' });
    expect(intruderConflicts.length).toBe(0);
    // 对照:owner 可见该 open 冲突(卷入自己的两条 fact),证明冲突真实存在。
    const ownerConflicts = await listFactConflicts(owner, { sourceId: victim, status: 'open' });
    expect(ownerConflicts.some((c) => (c.factIdA === factA && c.factIdB === factB) || (c.factIdA === factB && c.factIdB === factA))).toBe(true);

    // ── 面④:版本历史越权 → 读他人私有条目版本历史被拒(权限错误)──
    await expect(listPageVersions(intruder, { sourceId: victim, slug: `vdoc-${tok}` })).rejects.toThrow();
    // 对照:owner 可读(不抛,返回数组;直插页无版本行时为空,但访问被授权)。
    const ownerVersions = await listPageVersions(owner, { sourceId: victim, slug: `vdoc-${tok}` });
    expect(Array.isArray(ownerVersions)).toBe(true);
  } finally {
    if (savedBaseUrl !== undefined) process.env.EMBEDDING_BASE_URL = savedBaseUrl;
  }
});

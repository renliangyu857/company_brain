// 015 · T2 · 条目问答(N-6)确定性主路径考卷:AM-1509(真合成/无证据不空编/失败降级)+
//   AM-1510(条目内追问锚定条目+auto 邻域)+ AM-1511(互链扩展第三路进 RRF 不回改 004)+
//   AM-1512(引用五字段 locator + 来源条目标注,邻域不冒充本条目)。
// 断言口径 = ask.answer!=写死串 且 LLM spy 调用次数 / citations slug 收敛 / matchTypes 含 'link-expansion' 且既有路不改写 /
//   locator 五字段指向真实 chunk + sourceEntry.relation。
// 真 postgres:5432,页/链/chunk 直插;卸 EMBEDDING_BASE_URL 强制向量路降级 → 关键词路确定性(与 004 search.test 同法),
//   LLM 客户端接口层 patch spy(不真调网关;真合成能用级归 AM-1517 门控)。
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { randomUUID } from 'node:crypto';
import type { UserContext } from '@ff/contracts';
import { closeNanoBrainPool, getNanoBrainPool } from '../db';
import { migrateNanoBrainDatabase } from '../migrations';
import { askNanoBrain, ASK_DEGRADED_PREFIX, ASK_NO_EVIDENCE_NOTE, type AskLlmClient } from './ask';
import { searchNanoBrain } from './search';
import { createPublicSource } from './sources';

// search.ts 旧写死串常量(FR-387 要求删除):任何真合成答案都不得等于它。
const OLD_STUB_ANSWER = '第一阶段问答仅返回检索引用，暂不调用生成模型。请参考 citations。';

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx('admin-ask-t2', true);

let savedBaseUrl: string | undefined;
beforeAll(async () => {
  savedBaseUrl = process.env.EMBEDDING_BASE_URL;
  delete process.env.EMBEDDING_BASE_URL; // 向量路瞬时降级 → 关键词路确定性(不等远程超时)。
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  if (savedBaseUrl !== undefined) process.env.EMBEDDING_BASE_URL = savedBaseUrl;
  await closeNanoBrainPool();
});

async function insertPage(sourceId: string, slug: string, title: string, body: string): Promise<string> {
  const id = randomUUID();
  await getNanoBrainPool().query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by)
     VALUES ($1, $2, $3, $4, $5, $6, 'admin-ask-t2', 'admin-ask-t2')`,
    [id, sourceId, slug, title, body, `h-${id}`],
  );
  return id;
}

async function insertChunk(sourceId: string, pageId: string, slug: string, index: number, text: string): Promise<string> {
  const id = randomUUID();
  await getNanoBrainPool().query(
    `INSERT INTO chunks (id, page_id, source_id, slug, chunk_index, chunk_text, content_hash, embedding, embedding_model)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $8::vector, 'test-model')`,
    [id, pageId, sourceId, slug, index, text, `c-${id}`, '[0.1,0.2,0.3,0.4]'],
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
     VALUES ($1, $2, $3, $4, NULL, $5, $6, $7, $8, $9, 'admin-ask-t2')`,
    [randomUUID(), input.sourceId, input.fromPageId, input.fromSlug, input.toSlug, input.linkType, input.origin, `${input.origin}:${input.linkType}`, 0.9],
  );
}

// 计数 spy:验"有证据被调 / 无证据不调 / 失败降级"。返回值与 citations snippet 明显不同(证真合成非拼接)。
function makeSpy(answer: string | null): { client: AskLlmClient; calls: () => number } {
  let calls = 0;
  return {
    client: { async synthesize() { calls += 1; return answer; } },
    calls: () => calls,
  };
}

test('test_am1509_ask_real_synthesis_no_evidence_and_degrade', async () => {
  const tok = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `t1509-${tok}` });
  const token = `synth${tok}`;
  const pageId = await insertPage(source.id, `am1509-a-${tok}`, `条目 ${tok}`, `# 条目\n\n${token} 的关键正文段落`);
  await insertChunk(source.id, pageId, `am1509-a-${tok}`, 0, `${token} 的关键证据正文:营收增长明显`);

  // ① 有证据 → 调 LLM 合成:answer!=写死串、!=citations 逐字拼接、spy 被调 ≥1、citations 非空。
  const synthesized = '综合检索证据可知:该主题的营收呈增长态势[1]。';
  const spy = makeSpy(synthesized);
  const withEvidence = await askNanoBrain(admin, { query: token }, { llm: spy.client });
  expect(withEvidence.citations.length).toBeGreaterThanOrEqual(1);
  expect(withEvidence.answer).not.toBe(OLD_STUB_ANSWER);
  expect(withEvidence.answer).toBe(synthesized);
  // 非 citations 原文逐字拼接:合成答案不等于把 snippet 直接拼起来。
  const rawConcat = withEvidence.citations.map((c) => c.snippet).join('\n');
  expect(withEvidence.answer).not.toBe(rawConcat);
  expect(spy.calls()).toBeGreaterThanOrEqual(1);
  expect(withEvidence.llmUsed).toBe(true);
  expect(withEvidence.degraded).toBe(false);

  // ② 无证据(问知识库里没有的事)→ 显式 note、spy 调用=0(不空编)。
  const absent = makeSpy('不应被调用');
  const noEvidence = await askNanoBrain(admin, { query: `absent-${randomUUID()}` }, { llm: absent.client });
  expect(noEvidence.citations.length).toBe(0);
  expect(noEvidence.answer).toContain(ASK_NO_EVIDENCE_NOTE);
  expect(noEvidence.answer).not.toBe(OLD_STUB_ANSWER);
  expect(absent.calls()).toBe(0);
  expect(noEvidence.noEvidence).toBe(true);
  expect(noEvidence.llmUsed).toBe(false);

  // ③ LLM 失败(返回 null)→ 降级为证据摘要 + 可见降级标注、citations 仍在、非写死串。
  const failNull = makeSpy(null);
  const degraded = await askNanoBrain(admin, { query: token }, { llm: failNull.client });
  expect(degraded.degraded).toBe(true);
  expect(degraded.llmUsed).toBe(false);
  expect(degraded.answer).toContain(ASK_DEGRADED_PREFIX);
  expect(degraded.answer).not.toBe(OLD_STUB_ANSWER);
  expect(degraded.citations.length).toBeGreaterThanOrEqual(1);

  // ③' LLM 抛错 → 同样降级(catch 覆盖)。
  const throwing: AskLlmClient = { async synthesize() { throw new Error('gateway down'); } };
  const degradedThrow = await askNanoBrain(admin, { query: token }, { llm: throwing });
  expect(degradedThrow.degraded).toBe(true);
  expect(degradedThrow.answer).toContain(ASK_DEGRADED_PREFIX);
  expect(degradedThrow.citations.length).toBeGreaterThanOrEqual(1);
});

test('test_am1510_entry_scoped_ask_anchors_neighborhood', async () => {
  const tok = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `t1510-${tok}` });
  const bt = `broad${tok}`; // 广谱 token,四个条目 chunk 都含之。
  const anchor = `am1510-anchor-${tok}`;
  const neighbor = `am1510-neighbor-${tok}`;
  const unrelated = `am1510-unrelated-${tok}`;

  const aId = await insertPage(source.id, anchor, 'Anchor', `# Anchor\n\n${bt} 锚定条目正文`);
  await insertChunk(source.id, aId, anchor, 0, `${bt} 锚定条目的证据正文`);
  const bId = await insertPage(source.id, neighbor, 'Neighbor', `# Neighbor\n\n${bt} 关联条目正文`);
  await insertChunk(source.id, bId, neighbor, 0, `${bt} 关联条目的证据正文`);
  const dId = await insertPage(source.id, unrelated, 'Unrelated', `# Unrelated\n\n${bt} 无关条目正文`);
  await insertChunk(source.id, dId, unrelated, 0, `${bt} 无关条目的证据正文`);

  // 另一 source 同 token(限定 source_id 后应被排除)。
  const source2 = await createPublicSource(admin, { name: `t1510x-${tok}` });
  const cross = `am1510-cross-${tok}`;
  const eId = await insertPage(source2.id, cross, 'Cross', `# Cross\n\n${bt} 跨 source 正文`);
  await insertChunk(source2.id, eId, cross, 0, `${bt} 跨 source 证据正文`);

  // auto 链 anchor→neighbor(进检索邻域)。
  await insertLink({ sourceId: source.id, fromPageId: aId, fromSlug: anchor, toSlug: neighbor, linkType: 'related', origin: 'auto' });

  const spy = makeSpy('合成答案');

  // 带 entry_slug:citations 全落 {anchor ∪ neighbor}、限定 source_id、越界=0。
  const scoped = await askNanoBrain(admin, { query: bt, source_id: source.id, entry_slug: anchor }, { llm: spy.client });
  expect(scoped.citations.length).toBeGreaterThanOrEqual(1);
  const outOfBounds = scoped.citations.filter((c) => c.slug !== anchor && c.slug !== neighbor);
  expect(outOfBounds.length).toBe(0); // 越界 citation=0(unrelated D、跨 source E 都不进)。
  expect(scoped.citations.every((c) => c.sourceId === source.id)).toBe(true); // 限定 source_id。
  expect(scoped.citations.some((c) => c.slug === neighbor)).toBe(true); // auto 邻域进补充证据。
  expect(scoped.entryScoped).toBe(true);

  // 不带 entry_slug:退化全 source 检索 → 无关条目 D 也进(与全库问一致)。
  const full = await askNanoBrain(admin, { query: bt, source_id: source.id }, { llm: spy.client });
  expect(full.citations.some((c) => c.slug === unrelated)).toBe(true);
  expect(full.entryScoped).toBe(false);
});

test('test_am1511_link_expansion_third_route_rrf', async () => {
  const tok = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `t1511-${tok}` });
  const kw = `kw${tok}`; // 仅 anchor chunk 含此关键词。
  const anchor = `am1511-anchor-${tok}`;
  const neighbor = `am1511-neighbor-${tok}`;
  const suggested = `am1511-sugg-${tok}`;

  const aId = await insertPage(source.id, anchor, 'Anchor', `# Anchor\n\n${kw} 锚定正文`);
  const aChunk = await insertChunk(source.id, aId, anchor, 0, `${kw} 锚定条目关键词命中正文`);
  const bId = await insertPage(source.id, neighbor, 'Neighbor', `# Neighbor\n\n关联正文`);
  const bChunk = await insertChunk(source.id, bId, neighbor, 0, `neighborbody${tok} 关联条目正文(不含关键词)`);
  const cId = await insertPage(source.id, suggested, 'Suggested', `# Suggested\n\n候选正文`);
  await insertChunk(source.id, cId, suggested, 0, `suggbody${tok} 建议条目正文`);

  // auto 链 anchor→neighbor(进检索邻域第三路);suggested 链 anchor→suggested(不进)。
  await insertLink({ sourceId: source.id, fromPageId: aId, fromSlug: anchor, toSlug: neighbor, linkType: 'related', origin: 'auto' });
  await insertLink({ sourceId: source.id, fromPageId: aId, fromSlug: anchor, toSlug: suggested, linkType: 'related', origin: 'suggested' });

  const res = await searchNanoBrain(admin, { query: kw, source_id: source.id, entry_slug: anchor });

  // ① 邻域 chunk 结果 matchTypes 含 'link-expansion'(命中数 ≥1),且就是 neighbor 的 chunk。
  const expansionHits = res.results.filter((r) => r.matchTypes.includes('link-expansion'));
  expect(expansionHits.length).toBeGreaterThanOrEqual(1);
  const bHit = res.results.find((r) => r.chunkId === bChunk);
  expect(bHit).toBeTruthy();
  expect(bHit!.matchTypes).toContain('link-expansion');
  // neighbor 不含关键词 → 不应带 keyword(只走第三路)。
  expect(bHit!.matchTypes).not.toContain('keyword');

  // ② 既有 keyword 命中 chunk(anchor)的 matchTypes 不被 link-expansion 改写:仍含 'keyword'。
  const aHit = res.results.find((r) => r.chunkId === aChunk);
  expect(aHit).toBeTruthy();
  expect(aHit!.matchTypes).toContain('keyword');

  // ③ suggested 邻域条目 chunk 不因 link-expansion 进结果。
  expect(res.results.find((r) => r.slug === suggested)).toBeUndefined();
});

test('test_am1512_citation_locator_and_source_attribution', async () => {
  const tok = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `t1512-${tok}` });
  const bt = `cite${tok}`;
  const anchor = `am1512-anchor-${tok}`;
  const neighbor = `am1512-neighbor-${tok}`;

  const aId = await insertPage(source.id, anchor, 'Anchor', `# Anchor\n\n${bt} 锚定正文`);
  await insertChunk(source.id, aId, anchor, 0, `${bt} 锚定条目证据`);
  const bId = await insertPage(source.id, neighbor, 'Neighbor', `# Neighbor\n\n${bt} 关联正文`);
  await insertChunk(source.id, bId, neighbor, 0, `${bt} 关联条目证据`);
  await insertLink({ sourceId: source.id, fromPageId: aId, fromSlug: anchor, toSlug: neighbor, linkType: 'related', origin: 'auto' });

  const spy = makeSpy('合成答案');
  const res = await askNanoBrain(admin, { query: bt, source_id: source.id, entry_slug: anchor }, { llm: spy.client });
  expect(res.citations.length).toBeGreaterThanOrEqual(2);

  const pool = getNanoBrainPool();
  for (const c of res.citations) {
    // ① locator 五字段 present（+ entrySlug）且指向真实 chunk/page。
    expect(typeof c.locator.chunkId).toBe('string');
    expect(c.locator.chunkId.length).toBeGreaterThan(0);
    expect(c.locator.pageId.length).toBeGreaterThan(0);
    expect(c.locator.sourceId).toBe(source.id);
    expect(c.locator.slug.length).toBeGreaterThan(0);
    expect(typeof c.locator.chunkIndex).toBe('number');
    expect(c.locator.entrySlug).toBe(c.slug);
    const chunkRow = await pool.query('SELECT page_id FROM chunks WHERE id = $1', [c.locator.chunkId]);
    expect(chunkRow.rowCount).toBe(1);
    expect(chunkRow.rows[0]!.page_id).toBe(c.locator.pageId);
    const pageRow = await pool.query('SELECT 1 FROM pages WHERE id = $1', [c.locator.pageId]);
    expect(pageRow.rowCount).toBe(1);
    // ② 来源条目标注:本条目 vs 关联条目可区分。
    expect(c.sourceEntry).toBeTruthy();
    expect(c.sourceEntry!.relation).toBe(c.slug === anchor ? 'anchor' : 'neighbor');
    expect(c.sourceEntry!.slug).toBe(c.slug);
  }

  // 本条目与关联条目均出现且可区分。
  expect(res.citations.some((c) => c.slug === anchor && c.sourceEntry!.relation === 'anchor')).toBe(true);
  expect(res.citations.some((c) => c.slug === neighbor && c.sourceEntry!.relation === 'neighbor')).toBe(true);
  // ③ 邻域证据冒充成本条目的 citation 数=0(neighbor 不得标 anchor)。
  const impostors = res.citations.filter((c) => c.slug !== anchor && c.sourceEntry!.relation === 'anchor');
  expect(impostors.length).toBe(0);
});

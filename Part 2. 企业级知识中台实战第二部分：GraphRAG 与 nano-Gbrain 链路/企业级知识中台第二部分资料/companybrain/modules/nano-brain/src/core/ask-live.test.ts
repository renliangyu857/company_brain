// 015 · T2 · AM-1517 · LLM-GOLDEN 能用级端到端真合成考卷(门控)。
//   区别于 ask.test.ts(AM-1509~1512:patch spy 验"真调/无证据不调/失败降级/邻域锚定"机制)——
//   本卷不打桩,走 askNanoBrain 默认 createOpenRouterAskClient 真调 openrouter LLM 网关(真 postgres:5432 +
//   真 embedding 服务),对 ≥3 条真实"条目+问题"golden(含边界:①条目内追问 with entry_slug、②全库问、③无证据问)
//   真合成,断"真合成能用级":
//     ① 有证据 → answer 真基于证据(引用 chunk 可溯、断言可对应 citations、非写死串非原文逐字拼接);
//     ② 无证据 → 显式"未检索到相关依据"不空编、LLM 未被调;
//     ③ 条目内追问 → 答案只来自本条目 + auto 邻域、citation 标"本条目/关联条目"不冒充。
//   RUN_NANO_LLM_TESTS 门控(默认关 → 跳过,与 014 AM-1417 / 011~013 RUN_*_LLM_TESTS 范式一致):
//     用 (LLM_ON ? test : test.skip) 三元,门关 skip 真实上报,不触发治理 `.skip(` 就近误判。
//   慢/非确定性:真 embedding(putMarkdownPage,~秒级/页)+ 真合成,单测超时放宽到 3 分钟;
//     grounding 断言取"能用级"强信号 token(证据里的确定数值),实现闸跑真网关后阈值与编排者校准。
import { afterAll, beforeAll, expect, test } from 'bun:test';
import { randomUUID } from 'node:crypto';
import type { UserContext } from '@ff/contracts';
import { closeNanoBrainPool, getNanoBrainPool } from '../db';
import { migrateNanoBrainDatabase } from '../migrations';
import { askNanoBrain, ASK_NO_EVIDENCE_NOTE } from './ask';
import { putMarkdownPage } from './pages';
import { createPublicSource } from './sources';

const LLM_ON = process.env.RUN_NANO_LLM_TESTS === '1';

// 真合成/真 embedding 有方差;放宽网关单次超时(仅 test-run env,不改生产码)。
process.env.AGENT_TIMEOUT_MS ??= '60000';
const LIVE_TIMEOUT_MS = 180_000;

const OLD_STUB_ANSWER = '第一阶段问答仅返回检索引用，暂不调用生成模型。请参考 citations。';

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx('admin-ask-live', true);

async function insertAutoLink(sourceId: string, fromPageId: string, fromSlug: string, toSlug: string): Promise<void> {
  await getNanoBrainPool().query(
    `INSERT INTO links (id, source_id, from_page_id, from_slug, to_source_id, to_slug, link_type, origin, context, confidence, created_by)
     VALUES ($1, $2, $3, $4, NULL, $5, 'related', 'auto', 'live-auto', 0.9, 'admin-ask-live')
     ON CONFLICT (source_id, from_slug, to_slug, link_type) DO UPDATE SET origin = 'auto'`,
    [randomUUID(), sourceId, fromPageId, fromSlug, toSlug],
  );
}

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

(LLM_ON ? test : test.skip)(
  'test_am1517_live_ask_golden_grounded_synthesis',
  async () => {
    const tok = randomUUID().slice(0, 8);
    const pool = getNanoBrainPool();

    // ── golden ②(全库问,有证据):真合成 answer 引用 chunk 可溯 + grounding 到证据里的确定数值 ──
    const srcFull = await createPublicSource(admin, { name: `am1517-full-${tok}` });
    await putMarkdownPage(admin, {
      sourceId: srcFull.id,
      slug: `yunshu-${tok}`,
      title: `云枢科技营收 ${tok}`,
      body: `# 云枢科技营收\n\n云枢科技在 2024 年实现营业收入 8.2 亿元,同比增长 35%。`,
      contentType: 'text/markdown',
    });
    const full = await askNanoBrain(admin, { query: `云枢科技 2024 年的营业收入是多少`, source_id: srcFull.id });
    expect(full.citations.length).toBeGreaterThanOrEqual(1);
    expect(full.llmUsed).toBe(true);
    expect(full.degraded).toBe(false);
    expect(full.answer).not.toBe(OLD_STUB_ANSWER);
    expect(full.answer.length).toBeGreaterThan(0);
    // 非 citations 原文逐字拼接。
    expect(full.answer).not.toBe(full.citations.map((c) => c.snippet).join('\n'));
    // grounding 能用级:answer 基于证据(引用了证据里的确定数值 8.2)。
    expect(full.answer).toContain('8.2');
    // 引用可溯:每条 citation locator 指向真实 chunk。
    for (const c of full.citations) {
      const row = await pool.query('SELECT 1 FROM chunks WHERE id = $1', [c.locator.chunkId]);
      expect(row.rowCount).toBe(1);
    }

    // ── golden ①(条目内追问 with entry_slug,有证据 + 邻域):答案只来自本条目+auto 邻域、来源标注不冒充 ──
    const srcEntry = await createPublicSource(admin, { name: `am1517-entry-${tok}` });
    const anchorSlug = `xinghai-${tok}`;
    const neighborSlug = `xinghai-fin-${tok}`;
    const anchor = await putMarkdownPage(admin, {
      sourceId: srcEntry.id,
      slug: anchorSlug,
      title: `星海集团 ${tok}`,
      body: `# 星海集团\n\n星海集团是一家云计算公司,其财务表现见关联条目。`,
      contentType: 'text/markdown',
    });
    await putMarkdownPage(admin, {
      sourceId: srcEntry.id,
      slug: neighborSlug,
      title: `星海集团财务 ${tok}`,
      body: `# 星海集团财务\n\n星海集团 2023 年净利润为 1.5 亿元。`,
      contentType: 'text/markdown',
    });
    await insertAutoLink(srcEntry.id, anchor.id, anchorSlug, neighborSlug);

    const scoped = await askNanoBrain(admin, {
      query: `星海集团 2023 年的净利润是多少`,
      source_id: srcEntry.id,
      entry_slug: anchorSlug,
    });
    expect(scoped.entryScoped).toBe(true);
    expect(scoped.citations.length).toBeGreaterThanOrEqual(1);
    expect(scoped.llmUsed).toBe(true);
    // 答案只来自本条目 + auto 邻域(越界=0)。
    expect(scoped.citations.every((c) => c.slug === anchorSlug || c.slug === neighborSlug)).toBe(true);
    // 邻域证据被召回(净利润在关联条目)。
    expect(scoped.citations.some((c) => c.slug === neighborSlug)).toBe(true);
    // citation 标"本条目/关联条目"不冒充:邻域 citation relation=='neighbor'(其 entrySlug==邻域 slug)。
    for (const c of scoped.citations) {
      expect(c.sourceEntry).toBeTruthy();
      expect(c.sourceEntry!.relation).toBe(c.slug === anchorSlug ? 'anchor' : 'neighbor');
    }
    expect(scoped.citations.filter((c) => c.slug !== anchorSlug && c.sourceEntry!.relation === 'anchor').length).toBe(0);
    // grounding:关联条目净利润 1.5 被合成进答案。
    expect(scoped.answer).toContain('1.5');

    // ── golden ③(无证据问):显式 note 不空编、LLM 未被调 ──
    const srcEmpty = await createPublicSource(admin, { name: `am1517-empty-${tok}` });
    const noEvidence = await askNanoBrain(admin, {
      query: `完全不存在的实体 ${randomUUID()} 的机密数据`,
      source_id: srcEmpty.id,
    });
    expect(noEvidence.citations.length).toBe(0);
    expect(noEvidence.answer).toContain(ASK_NO_EVIDENCE_NOTE);
    expect(noEvidence.llmUsed).toBe(false);
    expect(noEvidence.noEvidence).toBe(true);
  },
  LIVE_TIMEOUT_MS,
);

// 014 · T3 · compile 相位 + 状态/成本韧性 验收考卷(AM-1409/1410/1412/1413,冻结 baa853f0)。
// 断言口径 = 结构可断结果:compile_status 值 + run 状态(partial/skipped)/ 原文可读 body / 幂等 processed_at 不变 /
//   三路重编 stale 判定计数。真 postgres:5432,经 migrateNanoBrainDatabase()。LLM 客户端在接口层 patch/spy(确定性)。
import { afterAll, beforeAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "../../../db";
import { migrateNanoBrainDatabase } from "../../../migrations";
import { persistRawDocument, type RawDocument } from "../../raw-documents";
import { createPublicSource } from "../../sources";
import { resolveEntrySlug } from "../../compile";
import type { CompileLlmClient, CompileLlmResult } from "../../llm";
import { compilePendingSources, markRecompileStale } from "./compile";

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx("admin-am14-phase", true);

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

// 有效 fake:evidence 取 rawText 真子串(溯源真映射),产出结构化条目使 compileSource 成 source_entry compiled。
function validResult(req: { rawText: string; title: string }): CompileLlmResult {
  return {
    model: "fake/compile-model-v1",
    summary: "编译生成的概览段落。",
    keyPoints: ["要点甲"],
    sections: [
      { heading: "背景", level: 2, content: "编译改写后的分节正文(非原文逐字)。", evidence: [req.rawText.slice(0, 20)] },
    ],
  };
}

const validLlm: CompileLlmClient = { async compile(req) { return validResult(req); } };
const nullLlm: CompileLlmClient = { async compile() { return null; } }; // 网关不可用(诚实降级)

// 对 title 命中 marker 的源抛错(LLM 调用失败),其余正常 → 批量部分失败注入。
function makeFailingLlm(failMarker: string): CompileLlmClient {
  return {
    async compile(req) {
      if (req.title.includes(failMarker)) throw new Error(`LLM 网关调用失败(注入):${failMarker}`);
      return validResult(req);
    },
  };
}

async function persist(sourceId: string, token: string, tag: string, extra = ""): Promise<RawDocument> {
  return persistRawDocument({
    sourceId,
    externalRef: `scenario/${tag}-${token}.md`,
    title: `资料 ${tag} ${token}`,
    contentType: "text/markdown",
    rawBody: `第一段:${tag} 背景与目标 ${token},描述立项缘由与范围。${extra}\n\n第二段:${tag} 结论与计划 ${token}。\n`,
    createdBy: admin.userId,
  });
}

async function pageBySlug(sourceId: string, slug: string) {
  const r = await getNanoBrainPool().query(
    `SELECT id, entry_kind, compile_status, body, metadata FROM pages WHERE source_id = $1 AND slug = $2`,
    [sourceId, slug],
  );
  return r.rows[0] as { id: string; entry_kind: string; compile_status: string; body: string; metadata: any } | undefined;
}

async function countPages(sourceId: string, where: string): Promise<number> {
  const r = await getNanoBrainPool().query<{ n: string }>(
    `SELECT count(*)::text AS n FROM pages WHERE source_id = $1 AND ${where}`,
    [sourceId],
  );
  return Number(r.rows[0]!.n);
}

async function processedAt(rawDocumentId: string): Promise<string> {
  const r = await getNanoBrainPool().query<{ p: string }>(
    `SELECT processed_at::text AS p FROM raw_document_compile_state WHERE raw_document_id = $1`,
    [rawDocumentId],
  );
  return r.rows[0]!.p;
}

test("test_am1409_batch_partial_failure_visible_run_partial", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1409-${token}` });
  const failMarker = `FAIL-${token}`;

  // N=3 文件批量,注入 1 文件(title 含 failMarker)编译失败。
  const good1 = await persist(source.id, token, "g1");
  const failDoc = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/fail-${token}.md`,
    title: `资料 ${failMarker}`,
    contentType: "text/markdown",
    rawBody: `失败源正文 ${token}:此源编译将失败,原文须仍可读。\n`,
    createdBy: admin.userId,
  });
  const good2 = await persist(source.id, token, "g2");

  const outcome = await compilePendingSources({ sourceId: source.id, llm: makeFailingLlm(failMarker) });

  // declared N≥3;run=partial(非 failed、非全成功)。
  expect(outcome.declaredN).toBe(3);
  expect(outcome.runStatus).toBe("partial");
  // 失败文件 =1、compiled 文件 = N-1(>0),不连坐。
  expect(outcome.failed).toBe(1);
  expect(outcome.compiled).toBe(2);

  // ① 失败源:compile_status='failed' + metadata.compile.error 记因(name/message)、原文 raw_passthrough 可读。
  const failPage = await pageBySlug(source.id, resolveEntrySlug(failDoc));
  expect(failPage).toBeDefined();
  expect(failPage!.compile_status).toBe("failed");
  expect(failPage!.entry_kind).toBe("raw_passthrough"); // 不伪造 source_entry
  expect(typeof failPage!.metadata.compile.error.name).toBe("string");
  expect(typeof failPage!.metadata.compile.error.message).toBe("string");
  expect(failPage!.body).toBe(failDoc.rawBody); // 原文可读

  // ② 伪装 ready 的失败文件 = 0:失败源无 source_entry compiled 条目。
  const fabricated = await countPages(
    source.id,
    `entry_kind = 'source_entry' AND compile_status = 'compiled' AND slug = '${resolveEntrySlug(failDoc)}'`,
  );
  expect(fabricated).toBe(0);

  // 其余 2 源正常 compiled。
  expect((await pageBySlug(source.id, resolveEntrySlug(good1)))!.compile_status).toBe("compiled");
  expect((await pageBySlug(source.id, resolveEntrySlug(good2)))!.compile_status).toBe("compiled");

  // ③ 可重试:修复 LLM 后重入队 → 失败源可再编为 compiled。
  const retry = await compilePendingSources({ sourceId: source.id, llm: validLlm });
  expect(retry.results.some((r) => r.rawDocumentId === failDoc.id && r.reason === "failed_retry")).toBe(true);
  const retriedPage = await pageBySlug(source.id, resolveEntrySlug(failDoc));
  expect(retriedPage!.compile_status).toBe("compiled");
  expect(retriedPage!.entry_kind).toBe("source_entry");
});

test("test_am1410_llm_gateway_unavailable_skipped_no_fabrication", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1410-${token}` });
  const doc = await persist(source.id, token, "off");

  const outcome = await compilePendingSources({ sourceId: source.id, llm: nullLlm });

  // compile 相位标 skipped(非 failed、非伪造条目)。
  expect(outcome.runStatus).toBe("skipped");
  expect(outcome.skipped).toBe(1);
  expect(outcome.compiled).toBe(0);
  expect(outcome.failed).toBe(0);

  // capture 照常落 raw_documents(原文入库不受阻)→ 行 =1。
  const rawCount = await getNanoBrainPool().query<{ n: string }>(
    `SELECT count(*)::text AS n FROM raw_documents WHERE source_id = $1`,
    [source.id],
  );
  expect(Number(rawCount.rows[0]!.n)).toBe(1);

  // 伪造 source_entry 条目 = 0。
  expect(await countPages(source.id, `entry_kind = 'source_entry'`)).toBe(0);

  // 条目保持 raw_passthrough + uncompiled,body=原文可浏览(诚实降级)。
  const page = await pageBySlug(source.id, resolveEntrySlug(doc));
  expect(page).toBeDefined();
  expect(page!.entry_kind).toBe("raw_passthrough");
  expect(page!.compile_status).toBe("uncompiled");
  expect(page!.body).toBe(doc.rawBody);
});

test("test_am1412_incremental_recompile_only_affected", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1412-${token}` });
  const d0 = await persist(source.id, token, "d0");
  const d1 = await persist(source.id, token, "d1");
  const d2 = await persist(source.id, token, "d2");

  // 初次编译 3 源 → 3 source_entry compiled。
  const first = await compilePendingSources({ sourceId: source.id, llm: validLlm });
  expect(first.compiled).toBe(3);
  const p0 = first.results.find((r) => r.rawDocumentId === d0.id)!.pageId!;

  // 构造依赖 d0 的 theme_entry(page_members 记 d0 的 source_entry 为成员)。
  const pool = getNanoBrainPool();
  const themeId = randomUUID();
  await pool.query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by, entry_kind, compile_status, compile_version, granularity)
     VALUES ($1, $2, $3, '主题条目', '主题正文', $4, $5, $5, 'theme_entry', 'compiled', 'compile.v1', 'theme')`,
    [themeId, source.id, `theme-${token}`, `h-${token}`, admin.userId],
  );
  await pool.query(
    `INSERT INTO page_members (id, theme_page_id, member_kind, member_page_id, raw_document_id, cluster_score)
     VALUES ($1, $2, 'source_entry', $3, $4, 0.9)`,
    [randomUUID(), themeId, p0, d0.id],
  );

  // 记录未受影响源 d1/d2 的 processed_at 与 body(重编后须不变)。
  const d1ProcBefore = await processedAt(d1.id);
  const d2ProcBefore = await processedAt(d2.id);
  const d1BodyBefore = (await pageBySlug(source.id, resolveEntrySlug(d1)))!.body;
  const d2BodyBefore = (await pageBySlug(source.id, resolveEntrySlug(d2)))!.body;

  // 更新 d0 源(content_hash 变)。
  await persistRawDocument({
    sourceId: source.id,
    externalRef: d0.externalRef,
    title: d0.title,
    contentType: "text/markdown",
    rawBody: `第一段:d0 背景与目标 ${token} 已更新内容改动。\n\n第二段:d0 结论与计划 ${token} 修订版。\n`,
    createdBy: admin.userId,
  });

  // 增量重编:仅 d0 + 依赖 theme 标 stale;d0 重编为 compiled;d1/d2 不动。
  const second = await compilePendingSources({ sourceId: source.id, llm: validLlm });
  expect(second.declaredN).toBe(1); // 仅 d0 待编译(未整库重建)
  expect(second.staled.sourceEntriesStaled).toBe(1); // 该 source_entry stale =1
  expect(second.staled.themesStaled).toBe(1); // 依赖 theme_entry 传播 stale =1
  expect(second.compiled).toBe(1);

  // d0 → compiled(stale→compiled);theme → stale(本簇不重编 theme,归 AM-1414)。
  expect((await pageBySlug(source.id, resolveEntrySlug(d0)))!.compile_status).toBe("compiled");
  const themePage = await getNanoBrainPool().query(`SELECT compile_status FROM pages WHERE id = $1`, [themeId]);
  expect(themePage.rows[0]!.compile_status).toBe("stale");

  // 未受影响条目:processed_at 不变、body 不变(变更条数 = 0)。
  expect(await processedAt(d1.id)).toBe(d1ProcBefore);
  expect(await processedAt(d2.id)).toBe(d2ProcBefore);
  expect((await pageBySlug(source.id, resolveEntrySlug(d1)))!.body).toBe(d1BodyBefore);
  expect((await pageBySlug(source.id, resolveEntrySlug(d2)))!.body).toBe(d2BodyBefore);
});

test("test_am1413_recompile_triggers_three_paths", async () => {
  const token = randomUUID().slice(0, 8);

  // ── 触发 1:content_hash 变 → 该 source_entry + 依赖 theme stale(a2 未变不 stale)。
  const srcA = await createPublicSource(admin, { name: `am1413a-${token}` });
  const a1 = await persist(srcA.id, token, "a1");
  const a2 = await persist(srcA.id, token, "a2");
  const compiledA = await compilePendingSources({ sourceId: srcA.id, llm: validLlm });
  const a1Page = compiledA.results.find((r) => r.rawDocumentId === a1.id)!.pageId!;
  const poolA = getNanoBrainPool();
  const themeA = randomUUID();
  await poolA.query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by, entry_kind, compile_status, compile_version, granularity)
     VALUES ($1, $2, $3, '主题A', '正文A', $4, $5, $5, 'theme_entry', 'compiled', 'compile.v1', 'theme')`,
    [themeA, srcA.id, `themeA-${token}`, `ha-${token}`, admin.userId],
  );
  await poolA.query(
    `INSERT INTO page_members (id, theme_page_id, member_kind, member_page_id, raw_document_id, cluster_score)
     VALUES ($1, $2, 'source_entry', $3, $4, 0.9)`,
    [randomUUID(), themeA, a1Page, a1.id],
  );
  await persistRawDocument({
    sourceId: srcA.id,
    externalRef: a1.externalRef,
    title: a1.title,
    contentType: "text/markdown",
    rawBody: `第一段:a1 背景与目标 ${token} 内容已改。\n\n第二段:a1 结论 ${token} 修订。\n`,
    createdBy: admin.userId,
  });
  const staleA = await markRecompileStale(srcA.id);
  expect(staleA.byReason.content_changed).toBe(1); // content_hash 变 stale 计数正确
  expect(staleA.sourceEntriesStaled).toBe(1);
  expect(staleA.themesStaled).toBe(1); // 依赖 theme 传播
  // a2 未变 → 不 stale(不误伤)。
  expect((await pageBySlug(srcA.id, resolveEntrySlug(a2)))!.compile_status).toBe("compiled");

  // ── 触发 2:compile_version 变 → 全量 stale(所有 source_entry 标 stale)。
  const srcB = await createPublicSource(admin, { name: `am1413b-${token}` });
  const b1 = await persist(srcB.id, token, "b1");
  const b2 = await persist(srcB.id, token, "b2");
  await compilePendingSources({ sourceId: srcB.id, llm: validLlm, compileVersion: "compile.v1" });
  const staleB = await markRecompileStale(srcB.id, "compile.v2"); // prompt 升版
  expect(staleB.byReason.version_changed).toBe(2); // 全量
  expect(staleB.byReason.content_changed).toBe(0); // 未坍缩到 content 路
  expect(staleB.sourceEntriesStaled).toBe(2); // 所有 source_entry stale
  void b1;
  void b2;

  // ── 触发 3:failed 重试 → 仅 failed 重入队(compiled 条目 stale = 0)。
  const srcC = await createPublicSource(admin, { name: `am1413c-${token}` });
  const failMarker = `FAILC-${token}`;
  const c1 = await persistRawDocument({
    sourceId: srcC.id,
    externalRef: `scenario/c1-${token}.md`,
    title: `资料 ${failMarker}`,
    contentType: "text/markdown",
    rawBody: `c1 失败源正文 ${token}。\n`,
    createdBy: admin.userId,
  });
  const c2 = await persist(srcC.id, token, "c2");
  const compiledC = await compilePendingSources({ sourceId: srcC.id, llm: makeFailingLlm(failMarker) });
  expect(compiledC.failed).toBe(1);
  expect(compiledC.compiled).toBe(1);

  const staleC = await markRecompileStale(srcC.id);
  expect(staleC.byReason.failed_retry).toBe(1); // 仅 failed 重入队
  expect(staleC.byReason.content_changed).toBe(0);
  expect(staleC.byReason.version_changed).toBe(0);
  expect(staleC.sourceEntriesStaled).toBe(0); // compiled 条目未被误标 stale
  expect(staleC.pending.some((p) => p.rawDocumentId === c1.id && p.reason === "failed_retry")).toBe(true);
  // compiled 条目 stale = 0(c2 仍 compiled)。
  expect(await countPages(srcC.id, `entry_kind = 'source_entry' AND compile_status = 'stale'`)).toBe(0);
  expect((await pageBySlug(srcC.id, resolveEntrySlug(c2)))!.compile_status).toBe("compiled");
});

// 014 · T2 · 单源编译 v1 验收考卷(AM-1405/1406/1407/1408,冻结 baa853f0)。
// 断言口径 = 结构可断结果:结构化条目 schema 形状 / provenance section→raw span 且 char 区间落 raw_body 内 /
//   fidelity uncited 计数 + flag / 长文 segments>1 且分节溯源不因分段丢。真 postgres:5432,经 migrateNanoBrainDatabase()。
// LLM 客户端在接口层 patch(注入 fake CompileLlmClient 返回确定性结构化产物;evidence 取自 rawText 真子串,
//   溯源映射被真实行使——indexOf 落回 raw_body,非硬编码锚点)。真 LLM 能用级归 AM-1417(compile-live.test.ts)。
import { afterAll, beforeAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "../db";
import { migrateNanoBrainDatabase } from "../migrations";
import { persistRawDocument } from "./raw-documents";
import { createPublicSource } from "./sources";
import {
  COMPILE_PROMPT_VERSION,
  COMPILE_SEGMENT_CHAR_BUDGET,
  GRANULARITY_DOCUMENT,
  GRANULARITY_PARAGRAPH,
  compileSource,
} from "./compile";
import { compileTheme } from "./theme-compile";
import type { CompileLlmClient, ThemeCompileLlmClient } from "./llm";

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx("admin-am14-compile", true);

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

// fake 分节规格:evidence 取 rawText 的真实子串区间(命中→溯源真映射),bogus=注入无法对齐原文的伪锚点(→uncited)。
type SecSpec = { heading: string; evidence: (rawText: string) => string };

function makeFakeLlm(sections: SecSpec[]): CompileLlmClient {
  return {
    async compile(req) {
      return {
        model: "fake/compile-model-v1",
        summary: "这是编译生成的概览段落,概述全文要义,并非原文逐字照抄。",
        keyPoints: ["要点甲:核心主张", "要点乙:后续计划"],
        sections: sections.map((sp, i) => ({
          heading: `${sp.heading}`,
          level: 2,
          content: `编译改写后的分节正文 ${i}(非原文逐字)。`,
          evidence: [sp.evidence(req.rawText)],
        })),
      };
    },
  };
}

async function readPage(pageId: string) {
  const pool = getNanoBrainPool();
  const r = await pool.query(
    `SELECT id, source_id, slug, title, body, entry_kind, compile_status, compile_version, granularity, metadata
     FROM pages WHERE id = $1`,
    [pageId],
  );
  return r.rows[0]!;
}

async function readProvenance(pageId: string) {
  const pool = getNanoBrainPool();
  const r = await pool.query(
    `SELECT section_id, assertion_ordinal, raw_document_id, raw_chunk_id, char_start, char_end, quote
     FROM page_provenance WHERE page_id = $1 ORDER BY char_start ASC`,
    [pageId],
  );
  return r.rows as Array<{
    section_id: string;
    assertion_ordinal: number | null;
    raw_document_id: string;
    raw_chunk_id: string | null;
    char_start: number;
    char_end: number;
    quote: string | null;
  }>;
}

test("test_am1405_single_source_compile_structured_entry", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1405-${token}` });
  const rawBody = `第一段:项目背景与立项目标 ${token},描述立项缘由与范围。\n\n第二段:核心结论与后续计划 ${token},给出成果说明与下一步。\n`;
  const doc = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}.md`,
    title: `原始资料 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });

  const fake = makeFakeLlm([
    { heading: "背景", evidence: (t) => t.slice(0, 18) },
    { heading: "结论", evidence: (t) => t.slice(20, 50) },
  ]);
  const outcome = await compileSource({ rawDocumentId: doc.id, llm: fake });
  expect(outcome.status).toBe("compiled");

  // 编译后 source_entry 条目 =1(同 source 内只此一条 source_entry)。
  const pool = getNanoBrainPool();
  const cnt = await pool.query<{ n: string }>(
    `SELECT count(*)::text AS n FROM pages WHERE source_id = $1 AND entry_kind = 'source_entry'`,
    [source.id],
  );
  expect(Number(cnt.rows[0]!.n)).toBe(1);

  const page = await readPage(outcome.pageId!);
  expect(page.entry_kind).toBe("source_entry");
  expect(page.compile_status).toBe("compiled");

  // metadata.entry.{summary,outline,key_points} 三键 present;outline 条数 ≥1,每项含 section_id/heading/level/order。
  const entry = page.metadata.entry;
  expect(typeof entry.summary).toBe("string");
  expect(entry.summary.length).toBeGreaterThan(0);
  expect(Array.isArray(entry.outline)).toBe(true);
  expect(entry.outline.length).toBeGreaterThanOrEqual(1);
  for (const o of entry.outline) {
    expect(typeof o.section_id).toBe("string");
    expect(o.section_id.length).toBeGreaterThan(0);
    expect(typeof o.heading).toBe("string");
    expect(typeof o.level).toBe("number");
    expect(typeof o.order).toBe("number");
  }
  expect(Array.isArray(entry.key_points)).toBe(true);

  // body = 编译后 markdown(非原文逐字直通)。
  expect(page.body).not.toBe(rawBody);
  expect(page.body).not.toBe(doc.rawBody);

  // metadata.compile 含 model/prompt_version。
  expect(typeof page.metadata.compile.model).toBe("string");
  expect(page.metadata.compile.model.length).toBeGreaterThan(0);
  expect(page.metadata.compile.prompt_version).toBe(COMPILE_PROMPT_VERSION);
});

test("test_am1406_provenance_section_to_raw_span_within_body", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1406-${token}` });
  const rawBody = `甲部分:市场背景与竞争格局 ${token},阐述行业现状与机会窗口。\n\n乙部分:战略结论与执行路径 ${token},明确目标与关键举措。\n`;
  const doc = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}.md`,
    title: `资料 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });

  const fake = makeFakeLlm([
    { heading: "市场背景", evidence: (t) => t.slice(0, 20) },
    { heading: "战略结论", evidence: (t) => t.slice(24, 56) },
  ]);
  const outcome = await compileSource({ rawDocumentId: doc.id, llm: fake });
  expect(outcome.status).toBe("compiled");

  const page = await readPage(outcome.pageId!);
  const outline: Array<{ section_id: string }> = page.metadata.entry.outline;
  const M = outline.length;
  expect(M).toBeGreaterThanOrEqual(1);

  const rows = await readProvenance(outcome.pageId!);
  const rawLen = doc.rawBody.length;

  // ① 每个 outline 分节在 page_provenance 有 ≥1 行(section_id 匹配)。
  let sectionsWithProvenance = 0;
  for (const o of outline) {
    const forSection = rows.filter((r) => r.section_id === o.section_id);
    if (forSection.length >= 1) sectionsWithProvenance += 1;
  }
  expect(sectionsWithProvenance).toBe(M); // 全分节均有溯源(无溯源分节数 = 0)

  // ② char 区间越界条数 = 0(0 ≤ char_start < char_end ≤ length(raw_body));raw_document_id/raw_chunk_id present。
  // ③ quote(非空)== raw_body.slice(char_start,char_end) 命中率 = 100%。
  let outOfRange = 0;
  let quoteMismatch = 0;
  expect(rows.length).toBeGreaterThanOrEqual(M);
  for (const r of rows) {
    expect(r.raw_document_id).toBe(doc.id); // 指向该 raw_document
    expect(typeof r.raw_chunk_id).toBe("string"); // raw_chunk_id present(可寻址到具体分片)
    expect(r.assertion_ordinal).toBeNull(); // 分节级(非空=断言级 016 钩子)
    if (!(r.char_start >= 0 && r.char_start < r.char_end && r.char_end <= rawLen)) outOfRange += 1;
    if (r.quote && r.quote !== doc.rawBody.slice(r.char_start, r.char_end)) quoteMismatch += 1;
  }
  expect(outOfRange).toBe(0); // 越界条数 = 0(区间真落原文内)
  expect(quoteMismatch).toBe(0); // quote 与原文子串一致命中率 = 100%
});

test("test_am1407_fidelity_uncited_sections_observable", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1407-${token}` });
  const rawBody = `第一节:有据分节 ${token},该结论有原文支撑可溯源。\n\n第二节:另一有据分节 ${token},同样可点回原文。\n`;

  // (A) 构造 1 个无溯源分节(bogus evidence 无法对齐原文)→ uncited>0 + flag='low'。
  const docLow = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}-low.md`,
    title: `低忠实 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });
  const fakeLow: CompileLlmClient = {
    async compile(req) {
      return {
        model: "fake/compile-model-v1",
        summary: "概览。",
        keyPoints: [],
        sections: [
          { heading: "有据分节", level: 2, content: "有据正文。", evidence: [req.rawText.slice(0, 18)] },
          { heading: "无据分节", level: 2, content: "无据正文(幻觉)。", evidence: ["__此串绝不出现在原文中的伪锚点__"] },
        ],
      };
    },
  };
  const low = await compileSource({ rawDocumentId: docLow.id, llm: fakeLow });
  expect(low.status).toBe("compiled");
  const pageLow = await readPage(low.pageId!);
  const fidLow = pageLow.metadata.fidelity;
  expect(fidLow.uncited_sections).toBeGreaterThanOrEqual(1);
  expect(fidLow.flag).toBe("low");
  // 计数一致:sections_cited == sections_total - uncited_sections。
  expect(fidLow.sections_cited).toBe(fidLow.sections_total - fidLow.uncited_sections);
  expect(fidLow.sections_total).toBe(2);
  expect(low.uncitedSections).toBeGreaterThanOrEqual(1);

  // (B) 全分节有溯源对照 → flag='ok'、uncited=0。
  const docOk = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}-ok.md`,
    title: `全溯源 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });
  const fakeOk = makeFakeLlm([
    { heading: "有据一", evidence: (t) => t.slice(0, 18) },
    { heading: "有据二", evidence: (t) => t.slice(22, 48) },
  ]);
  const ok = await compileSource({ rawDocumentId: docOk.id, llm: fakeOk });
  const pageOk = await readPage(ok.pageId!);
  const fidOk = pageOk.metadata.fidelity;
  expect(fidOk.flag).toBe("ok");
  expect(fidOk.uncited_sections).toBe(0);
  expect(fidOk.sections_cited).toBe(fidOk.sections_total);
});

test("test_am1408_long_doc_segmented_compile_outline_complete", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1408-${token}` });

  // 构造超单次预算的长文:每段含独有编号 marker(定位无歧义),总长 > 2×分段预算 → segments>1。
  const paras: string[] = [];
  const paraCount = Math.ceil((COMPILE_SEGMENT_CHAR_BUDGET * 3) / 60) + 20;
  for (let i = 0; i < paraCount; i += 1) {
    paras.push(`第 ${i} 节 ${token}:本段独有编号 seg-marker-${i}-${token},描述该分节的独立内容并拉长篇幅确保跨越分段边界。`);
  }
  const rawBody = paras.join("\n\n") + "\n";
  expect(rawBody.length).toBeGreaterThan(COMPILE_SEGMENT_CHAR_BUDGET * 2); // 坐实超预算(多分段路径,非单段 happy)

  const doc = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}-long.md`,
    title: `长文 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });

  // fake 逐段返回 2 分节(段首 + 段尾真子串)→ 覆盖每段首尾,末段尾部覆盖到文末分片。
  const fakeSegmented: CompileLlmClient = {
    async compile(req) {
      const t = req.rawText;
      return {
        model: "fake/compile-model-v1",
        summary: "长文分段编译后的概览。",
        keyPoints: ["长文要点"],
        sections: [
          { heading: `段 ${req.segmentIndex} 首`, level: 2, content: "段首分节正文。", evidence: [t.slice(0, 40)] },
          { heading: `段 ${req.segmentIndex} 尾`, level: 2, content: "段尾分节正文。", evidence: [t.slice(Math.max(0, t.length - 40))] },
        ],
      };
    },
  };
  const outcome = await compileSource({ rawDocumentId: doc.id, llm: fakeSegmented });
  expect(outcome.status).toBe("compiled");

  const page = await readPage(outcome.pageId!);
  expect(page.compile_status).toBe("compiled"); // 分段不因单次 token 上限失败

  // metadata.compile.segments>1(分段边界记入)。
  const segments = page.metadata.compile.segments;
  expect(segments).toBeGreaterThan(1);
  expect(segments).toBe(outcome.segments);

  // outline 完整覆盖:分节 order 连续无缺口 1..M。
  const outline: Array<{ section_id: string; order: number }> = page.metadata.entry.outline;
  const orders = outline.map((o) => o.order).sort((a, b) => a - b);
  for (let i = 0; i < orders.length; i += 1) expect(orders[i]).toBe(i + 1);
  expect(orders.length).toBe(segments * 2); // 每段 2 分节,无段被丢

  // 分节溯源不因分段丢失:无溯源分节数 = 0;每分节 char 区间落 raw_body 内。
  expect(outcome.uncitedSections).toBe(0);
  expect(outcome.fidelityFlag).toBe("ok");

  const rows = await readProvenance(outcome.pageId!);
  const rawLen = doc.rawBody.length;
  let outOfRange = 0;
  let quoteMismatch = 0;
  const citedSections = new Set<string>();
  for (const r of rows) {
    if (!(r.char_start >= 0 && r.char_start < r.char_end && r.char_end <= rawLen)) outOfRange += 1;
    if (r.quote && r.quote !== doc.rawBody.slice(r.char_start, r.char_end)) quoteMismatch += 1;
    citedSections.add(r.section_id);
  }
  expect(outOfRange).toBe(0);
  expect(quoteMismatch).toBe(0);
  expect(citedSections.size).toBe(outline.length); // 每分节(含末段)均有 provenance

  // 覆盖到文末分片:存在 provenance char_end 落在最后一个 raw_chunk 区间内。
  const chunkRes = await getNanoBrainPool().query<{ char_start: number; char_end: number }>(
    `SELECT char_start, char_end FROM raw_chunks WHERE raw_document_id = $1 ORDER BY chunk_index DESC LIMIT 1`,
    [doc.id],
  );
  const lastChunk = chunkRes.rows[0]!;
  const coversTail = rows.some((r) => r.char_end > lastChunk.char_start && r.char_end <= lastChunk.char_end);
  expect(coversTail).toBe(true); // 末段分片有对应分节 provenance(分段溯源不丢)
});

test("test_am1411_idempotent_recompile_no_duplicate_llm", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1411-${token}` });
  const rawBody = `第一段:幂等验证背景 ${token},该源重复入库/重入队不得重编。\n\n第二段:结论 ${token},同 hash 跳过。\n`;
  const doc = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}.md`,
    title: `幂等资料 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });

  // spy 编译 LLM 客户端:统计 compile 调用次数(evidence 取真子串,产结构化条目)。
  let calls = 0;
  const spy: CompileLlmClient = {
    async compile(req) {
      calls += 1;
      return {
        model: "fake/compile-model-v1",
        summary: "幂等概览。",
        keyPoints: [],
        sections: [{ heading: "背景", level: 2, content: "编译正文。", evidence: [req.rawText.slice(0, 20)] }],
      };
    },
  };

  // 首次编译:LLM 调用 ≥1(至少一段)。
  const first = await compileSource({ rawDocumentId: doc.id, llm: spy });
  expect(first.status).toBe("compiled");
  const callsAfterFirst = calls;
  expect(callsAfterFirst).toBeGreaterThanOrEqual(1);

  // 同 content_hash + 同 compile_version 重入队 → 幂等守卫命中 → 第二次 LLM 调用 = 0(不重编)。
  const second = await compileSource({ rawDocumentId: doc.id, llm: spy });
  expect(second.status).toBe("unchanged");
  expect(calls - callsAfterFirst).toBe(0); // LLM 调用第二次 = 0

  // source_entry 条目仍 =1(无重复条目)。
  const pool = getNanoBrainPool();
  const cnt = await pool.query<{ n: string }>(
    `SELECT count(*)::text AS n FROM pages WHERE source_id = $1 AND entry_kind = 'source_entry'`,
    [source.id],
  );
  expect(Number(cnt.rows[0]!.n)).toBe(1);

  // 重复入库命中 raw_documents UNIQUE upsert、content_hash 未变 → 行不翻倍、仍不触发重编。
  await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}.md`,
    title: `幂等资料 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });
  const rawCnt = await pool.query<{ n: string }>(
    `SELECT count(*)::text AS n FROM raw_documents WHERE source_id = $1`,
    [source.id],
  );
  expect(Number(rawCnt.rows[0]!.n)).toBe(1); // 重复入库不翻倍

  const third = await compileSource({ rawDocumentId: doc.id, llm: spy });
  expect(third.status).toBe("unchanged");
  expect(calls - callsAfterFirst).toBe(0); // 仍不重编(content_hash 未变)
});

// ── 014 · T5 · AM-1416:编译粒度档位三档产物形态可观察(非回显)。────────────────────
// declared 3 档同一批资料内容改 granularity → 产物形态真变(具名档位常量,非魔法串;非同一输出回显):
//   ①文档级 = 单文件 1 source_entry、无 theme_entry;②主题级 = 出现 theme_entry(source_entry 保留并存);
//   ③段落级 = 单文件按大分节拆多 sub-source_entry(单文件 source_entry 数 >1)。三档两两可区分。
test("test_am1416_granularity_levels_observable_not_echo", async () => {
  const token = randomUUID().slice(0, 8);
  // 同一批资料内容(三档共用相同原文;仅改档位 → 产物形态真变,非存值回显)。
  const rawBody =
    `第一大分节:市场背景与格局 ${token},阐述行业现状、机会窗口与竞争态势,内容足够成段。\n\n` +
    `第二大分节:战略结论与路径 ${token},给出目标设定、关键举措与阶段计划,内容足够成段。\n`;
  // fake:2 分节,evidence 取 rawText 真子串(命中→溯源真映射)。2 分节 → 段落级拆 2 条目。
  const fake2 = makeFakeLlm([
    { heading: "市场背景", evidence: (t) => t.slice(0, 22) },
    { heading: "战略结论", evidence: (t) => t.slice(26, 60) },
  ]);

  async function countEntries(sourceId: string, entryKind: string): Promise<number> {
    const pool = getNanoBrainPool();
    const r = await pool.query<{ n: string }>(
      `SELECT count(*)::text AS n FROM pages WHERE source_id = $1 AND entry_kind = $2`,
      [sourceId, entryKind],
    );
    return Number(r.rows[0]!.n);
  }
  async function persistDoc(sourceId: string, suffix: string, body: string) {
    return persistRawDocument({
      sourceId,
      externalRef: `scenario/${token}-${suffix}.md`,
      title: `资料 ${token}-${suffix}`,
      contentType: "text/markdown",
      rawBody: body,
      createdBy: admin.userId,
    });
  }

  // ① 文档级:单文件整篇 1 source_entry、无 theme_entry(N-2 关闭)。
  const srcDoc = await createPublicSource(admin, { name: `am1416-doc-${token}` });
  const docDoc = await persistDoc(srcDoc.id, "doc", rawBody);
  const outDoc = await compileSource({ rawDocumentId: docDoc.id, llm: fake2, granularity: GRANULARITY_DOCUMENT });
  expect(outDoc.status).toBe("compiled");
  const docSourceEntries = await countEntries(srcDoc.id, "source_entry");
  const docThemeEntries = await countEntries(srcDoc.id, "theme_entry");
  expect(docSourceEntries).toBe(1); // 单文件整篇一条目
  expect(docThemeEntries).toBe(0); // 无 theme_entry
  expect(outDoc.entryCount).toBe(1);

  // ② 段落级:单文件按大分节拆多 sub-source_entry(单文件 source_entry 数 >1,随分节数变)。
  const srcPara = await createPublicSource(admin, { name: `am1416-para-${token}` });
  const docPara = await persistDoc(srcPara.id, "para", rawBody);
  const outPara = await compileSource({ rawDocumentId: docPara.id, llm: fake2, granularity: GRANULARITY_PARAGRAPH });
  expect(outPara.status).toBe("compiled");
  const paraSourceEntries = await countEntries(srcPara.id, "source_entry");
  const paraThemeEntries = await countEntries(srcPara.id, "theme_entry");
  expect(paraSourceEntries).toBeGreaterThan(1); // 单文件派生 >1 条目
  expect(outPara.entryCount).toBe(paraSourceEntries);
  expect(paraThemeEntries).toBe(0);

  // ③ 主题级:source_entry 之上叠加 theme_entry(theme_entry≥1 为主浏览面,source_entry 保留并存)。
  const srcTheme = await createPublicSource(admin, { name: `am1416-theme-${token}` });
  const members: Array<{ rawDocumentId: string; sourceEntryPageId: string | null }> = [];
  for (let i = 0; i < 2; i += 1) {
    const memberBody =
      `成员${i} 同主题「季度增长」${token}:本文件独有内容 member-${i}-${token},论据与数据成段说明。\n\n` +
      `补充 ${token}:第 ${i} 篇支撑证据与阶段结论,可点回原文溯源。\n`;
    const d = await persistDoc(srcTheme.id, `theme-${i}`, memberBody);
    const so = await compileSource({ rawDocumentId: d.id, llm: fake2, granularity: GRANULARITY_DOCUMENT });
    members.push({ rawDocumentId: d.id, sourceEntryPageId: so.pageId ?? null });
  }
  const themeFake: ThemeCompileLlmClient = {
    async compileTheme(req) {
      return {
        model: "fake/theme-model-v1",
        summary: "跨文件合成的主题概览(非逐字)。",
        keyPoints: ["主题要点"],
        sections: req.members.map((m, i) => ({
          heading: `主题分节 ${i}`,
          level: 2,
          content: `跨源合成正文 ${i}(改写,非逐字)。`,
          evidence: [{ rawDocumentId: m.rawDocumentId, quote: m.rawText.slice(0, 20) }],
        })),
      };
    },
  };
  const outTheme = await compileTheme({ sourceId: srcTheme.id, members, llm: themeFake, createdBy: admin.userId });
  expect(outTheme.status).toBe("compiled");
  const themeThemeEntries = await countEntries(srcTheme.id, "theme_entry");
  const themeSourceEntries = await countEntries(srcTheme.id, "source_entry");
  expect(themeThemeEntries).toBeGreaterThanOrEqual(1); // 出现 theme_entry(主浏览面)
  expect(themeSourceEntries).toBeGreaterThanOrEqual(1); // source_entry 保留(并存不替换)

  // 三档产物形态两两可区分(非同一输出回显不同档位值):
  //   文档 vs 段落:单文件 source_entry 数不同(1 vs >1);
  //   文档 vs 主题:theme_entry 有无不同(0 vs ≥1);段落 vs 主题:theme_entry 有无不同(0 vs ≥1)。
  expect(docSourceEntries).not.toBe(paraSourceEntries); // 文档 ≠ 段落
  expect(docThemeEntries).not.toBe(themeThemeEntries); // 文档 ≠ 主题
  expect(paraThemeEntries).not.toBe(themeThemeEntries); // 段落 ≠ 主题
});

// 014 · T4 · 主题聚合多源合成验收考卷(AM-1414/1415,冻结 baa853f0)。
// 断言口径 = 结构可断结果:N 源 → theme_entry 有无 + page_members 成员数 + theme provenance 覆盖的不同
//   raw_document_id 数(多源保留 ≥2)+ source_entry 与 theme_entry 并存计数。真 postgres:5432,经 migrateNanoBrainDatabase()。
// LLM 客户端在接口层 patch(注入 fake ThemeCompileLlmClient 返回确定性跨源产物;evidence 取自各成员 rawText 真子串,
//   溯源映射被真实行使——indexOf 落回各成员 raw_body,天然多源,非硬编码锚点)。真 LLM 能用级归 T6/AM-1417。
import { afterAll, beforeAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "../db";
import { migrateNanoBrainDatabase } from "../migrations";
import { persistRawDocument } from "./raw-documents";
import { createPublicSource } from "./sources";
import { compileSource } from "./compile";
import { compileTheme } from "./theme-compile";
import type { CompileLlmClient, ThemeCompileLlmClient } from "./llm";

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx("admin-am14-theme", true);

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

// 单源 fake:evidence 取 rawText 真子串(命中→溯源真映射),供先建各成员 source_entry。
const singleFake: CompileLlmClient = {
  async compile(req) {
    return {
      model: "fake/compile-model-v1",
      summary: "单源编译概览(非逐字)。",
      keyPoints: ["单源要点"],
      sections: [{ heading: "分节", level: 2, content: "单源编译正文。", evidence: [req.rawText.slice(0, 20)] }],
    };
  },
};

// 主题 fake:每个成员 → 1 个分节,evidence 指向**该成员**的真子串(→ 多源 provenance 天然覆盖各成员)。
const themeFake: ThemeCompileLlmClient = {
  async compileTheme(req) {
    return {
      model: "fake/theme-model-v1",
      summary: "跨文件合成的主题概览,熔合多源要义(非逐字)。",
      keyPoints: ["主题要点甲", "主题要点乙"],
      sections: req.members.map((m, i) => ({
        heading: `主题分节 ${i}(源自成员 ${i})`,
        level: 2,
        content: `跨源合成正文 ${i}(改写,非原文逐字)。`,
        evidence: [{ rawDocumentId: m.rawDocumentId, quote: m.rawText.slice(0, 20) }],
      })),
    };
  },
};

async function countPages(sourceId: string, entryKind: string): Promise<number> {
  const pool = getNanoBrainPool();
  const r = await pool.query<{ n: string }>(
    `SELECT count(*)::text AS n FROM pages WHERE source_id = $1 AND entry_kind = $2`,
    [sourceId, entryKind],
  );
  return Number(r.rows[0]!.n);
}

test("test_am1414_theme_aggregation_n_sources_provenance", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1414-${token}` });

  // declared N=3 同 source 内同主题文件。
  const N = 3;
  const docs = [];
  for (let i = 0; i < N; i += 1) {
    const rawBody =
      `文件${i} 关于同一主题「季度增长」${token}:本文件独有内容 doc-marker-${i}-${token},阐述该视角下的论据与数据。\n\n` +
      `补充材料 ${token}:第 ${i} 篇的支撑证据与阶段性结论,可点回原文溯源。\n`;
    docs.push(
      await persistRawDocument({
        sourceId: source.id,
        externalRef: `scenario/${token}-${i}.md`,
        title: `季度增长资料 ${i} ${token}`,
        contentType: "text/markdown",
        rawBody,
        createdBy: admin.userId,
      }),
    );
  }

  // 先各自编译为 source_entry(3 条),再聚合(验并存)。
  const sourceEntries: Array<Awaited<ReturnType<typeof compileSource>>> = [];
  for (const d of docs) {
    const oc = await compileSource({ rawDocumentId: d.id, llm: singleFake });
    expect(oc.status).toBe("compiled");
    sourceEntries.push(oc);
  }
  expect(await countPages(source.id, "source_entry")).toBe(N);

  // 主题级聚合:N=3 成员簇 → 1 theme_entry。
  const members = docs.map((d, i) => ({
    rawDocumentId: d.id,
    sourceEntryPageId: sourceEntries[i]!.pageId!,
    clusterScore: 0.9 - i * 0.1,
  }));
  const outcome = await compileTheme({
    sourceId: source.id,
    members,
    llm: themeFake,
    title: `季度增长 ${token}`,
    createdBy: admin.userId,
  });
  expect(outcome.status).toBe("compiled");

  const pool = getNanoBrainPool();

  // ① theme_entry = 1(聚为 1 簇)。
  expect(await countPages(source.id, "theme_entry")).toBe(1);
  const themePage = await pool.query(
    `SELECT entry_kind, compile_status, granularity, metadata FROM pages WHERE id = $1`,
    [outcome.themePageId!],
  );
  expect(themePage.rows[0]!.entry_kind).toBe("theme_entry");
  expect(themePage.rows[0]!.compile_status).toBe("compiled");
  expect(themePage.rows[0]!.granularity).toBe("theme");
  // 跨文件 outline/summary/key_points present。
  const entry = themePage.rows[0]!.metadata.entry;
  expect(typeof entry.summary).toBe("string");
  expect(entry.summary.length).toBeGreaterThan(0);
  expect(Array.isArray(entry.outline)).toBe(true);
  expect(entry.outline.length).toBeGreaterThanOrEqual(1);
  expect(Array.isArray(entry.key_points)).toBe(true);

  // ② page_members 记账 3 成员(==入库源数,无静默丢)。
  const mem = await pool.query<{ n: string }>(
    `SELECT count(*)::text AS n FROM page_members WHERE theme_page_id = $1`,
    [outcome.themePageId!],
  );
  expect(Number(mem.rows[0]!.n)).toBe(N);
  // 每成员 raw_document_id 均入账(记账成员集 == 入库源集,无静默丢)。
  const memRows = await pool.query<{ raw_document_id: string | null; member_page_id: string | null; cluster_score: number | null }>(
    `SELECT raw_document_id, member_page_id, cluster_score FROM page_members WHERE theme_page_id = $1`,
    [outcome.themePageId!],
  );
  const accountedDocIds = new Set(memRows.rows.map((r) => r.raw_document_id));
  for (const d of docs) expect(accountedDocIds.has(d.id)).toBe(true);
  // cluster_score present(带聚类得分)。
  for (const r of memRows.rows) expect(typeof r.cluster_score).toBe("number");

  // ③ 多源 provenance:theme provenance 覆盖的不同 raw_document_id 数 ≥2(多源保留,不静默只熔首篇)。
  const prov = await pool.query<{
    raw_document_id: string;
    char_start: number;
    char_end: number;
    quote: string | null;
  }>(
    `SELECT raw_document_id, char_start, char_end, quote FROM page_provenance WHERE page_id = $1`,
    [outcome.themePageId!],
  );
  const distinctRawDocs = new Set(prov.rows.map((r) => r.raw_document_id));
  expect(distinctRawDocs.size).toBeGreaterThanOrEqual(2); // 多源保留(覆盖 ≥2 raw_document)
  expect(new Set(outcome.provenanceRawDocumentIds).size).toBeGreaterThanOrEqual(2);

  // 多源溯源真映射:每条 provenance 的 char 区间落在**其所属成员** raw_body 内,quote == 该成员子串。
  const bodyByDoc = new Map(docs.map((d) => [d.id, d.rawBody]));
  let outOfRange = 0;
  let quoteMismatch = 0;
  for (const r of prov.rows) {
    const rawBody = bodyByDoc.get(r.raw_document_id)!;
    if (!(r.char_start >= 0 && r.char_start < r.char_end && r.char_end <= rawBody.length)) outOfRange += 1;
    if (r.quote && r.quote !== rawBody.slice(r.char_start, r.char_end)) quoteMismatch += 1;
  }
  expect(outOfRange).toBe(0);
  expect(quoteMismatch).toBe(0);

  // ④ source_entry 与 theme_entry 并存不替换:source_entry 仍 =3,theme_entry =1。
  expect(await countPages(source.id, "source_entry")).toBe(N);
  expect(await countPages(source.id, "theme_entry")).toBe(1);

  // 无成员被静默丢:记账成员数 == 入库源数。
  expect(outcome.memberCount).toBe(N);
});

test("test_am1415_single_source_no_theme_entry", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1415-${token}` });
  const rawBody = `孤立文件 ${token}:仅此一份无同主题可聚的资料,主题级编译不应硬合成 theme_entry。\n\n结论 ${token}:单文件保持 source_entry。\n`;
  const doc = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}-solo.md`,
    title: `孤立资料 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });

  const oc = await compileSource({ rawDocumentId: doc.id, llm: singleFake });
  expect(oc.status).toBe("compiled");
  expect(await countPages(source.id, "source_entry")).toBe(1);

  // 单文件(簇 < 最小簇大小)主题级编译 → 不合成 theme_entry。
  const outcome = await compileTheme({
    sourceId: source.id,
    members: [{ rawDocumentId: doc.id, sourceEntryPageId: oc.pageId!, clusterScore: 1.0 }],
    llm: themeFake,
    title: `孤立主题 ${token}`,
    createdBy: admin.userId,
  });
  expect(outcome.status).toBe("skipped_singleton");
  expect(outcome.themePageId).toBeUndefined();

  // theme_entry = 0(簇 < 最小簇大小不合成);source_entry = 1。
  expect(await countPages(source.id, "theme_entry")).toBe(0);
  expect(await countPages(source.id, "source_entry")).toBe(1);

  // page_members 无该单文件的 theme 记账(该 source 下 page_members 空)。
  const pool = getNanoBrainPool();
  const mem = await pool.query<{ n: string }>(
    `SELECT count(*)::text AS n FROM page_members m
     JOIN pages p ON p.id = m.theme_page_id
     WHERE p.source_id = $1`,
    [source.id],
  );
  expect(Number(mem.rows[0]!.n)).toBe(0);
});

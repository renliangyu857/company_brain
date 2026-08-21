// 014 · T5 · 008 wiki 消费契约验收考卷(AM-1418,冻结 baa853f0)。
// 断言口径 = 结构可断结果:编译条目经 getPage/listPages(→ toPublicPage 序列化)对 008 wiki-browse 暴露——
//   ① back-compat:NanoPage{slug,title,body} 三字段仍 present(body=编译后 markdown,008 parseWikiSections 不破);
//   ② 附加结构:metadata.entry.outline + entry_kind/compile_status(供 008 大纲/思维导图、015 孤页/质量面板);
//   ③ raw_passthrough 存量页未编译时 body=原文可浏览、取列默认;④ provenance 按 page_id 可回读 section→raw span。
// 真 postgres:5432,经 migrateNanoBrainDatabase()。LLM 客户端接口层 patch(evidence 取 rawText 真子串,溯源真映射)。
import { afterAll, beforeAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "../db";
import { migrateNanoBrainDatabase } from "../migrations";
import { toPublicPage } from "../http/serializers";
import { persistRawDocument } from "./raw-documents";
import { createPublicSource } from "./sources";
import { compileSource } from "./compile";
import { getPage, listPages, putMarkdownPage } from "./pages";
import type { CompileLlmClient } from "./llm";

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx("admin-am14-pages", true);

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

// fake 编译客户端:2 分节,evidence 取 rawText 真子串(命中→溯源真映射),body=编译后 markdown(非逐字)。
const fake: CompileLlmClient = {
  async compile(req) {
    return {
      model: "fake/compile-model-v1",
      summary: "编译生成的概览段落,概述全文要义(非原文逐字)。",
      keyPoints: ["要点一:核心主张"],
      sections: [
        { heading: "背景", level: 2, content: "编译改写后的背景正文(非逐字)。", evidence: [req.rawText.slice(0, 20)] },
        { heading: "结论", level: 2, content: "编译改写后的结论正文(非逐字)。", evidence: [req.rawText.slice(24, 52)] },
      ],
    };
  },
};

test("test_am1418_nano_page_contract_for_wiki_consumption", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1418-${token}` });
  const rawBody =
    `甲节:契约背景 ${token},描述编译产物对 008 wiki 的消费契约要点与来龙去脉。\n\n` +
    `乙节:契约结论 ${token},明确 back-compat 三字段与附加结构的边界。\n`;
  const doc = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}.md`,
    title: `契约资料 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });
  const outcome = await compileSource({ rawDocumentId: doc.id, llm: fake });
  expect(outcome.status).toBe("compiled");

  // ① back-compat:getPage 返回 NanoPage{slug,title,body} 三字段 present(008 契约不破)。
  const page = await getPage(admin, { sourceId: source.id, slug: outcome.slug! });
  expect(typeof page.slug).toBe("string");
  expect(page.slug.length).toBeGreaterThan(0);
  expect(typeof page.title).toBe("string");
  expect(page.title.length).toBeGreaterThan(0);
  expect(typeof page.body).toBe("string");
  expect(page.body.length).toBeGreaterThan(0);
  // body = 编译后 markdown(含 ## 分节标题 → 008 parseWikiSections 能切出分节);非原文逐字直通。
  expect(page.body).toContain("## ");
  expect(page.body).not.toBe(doc.rawBody);

  // ② 附加结构:entry_kind/compile_status present + metadata.entry.outline(分节结构)present。
  expect(page.entryKind).toBe("source_entry");
  expect(page.compileStatus).toBe("compiled");
  const meta = page.metadata as any;
  expect(Array.isArray(meta.entry.outline)).toBe(true);
  expect(meta.entry.outline.length).toBeGreaterThanOrEqual(1);
  for (const o of meta.entry.outline) {
    expect(typeof o.section_id).toBe("string");
    expect(o.section_id.length).toBeGreaterThan(0);
    expect(typeof o.heading).toBe("string");
  }

  // toPublicPage 序列化对 008/015 暴露(snake_case;基础三字段 + 附加结构不破)。
  const pub = toPublicPage(page) as any;
  expect(typeof pub.slug).toBe("string");
  expect(typeof pub.title).toBe("string");
  expect(typeof pub.body).toBe("string");
  expect(pub.entry_kind).toBe("source_entry");
  expect(pub.compile_status).toBe("compiled");
  expect(pub.metadata.entry.outline.length).toBeGreaterThanOrEqual(1);

  // ③ provenance 按 page_id 查询可回读 section→raw span(条数 ≥1,char 区间落原文内,quote 为原文子串)。
  const prov = await getNanoBrainPool().query<{
    section_id: string;
    raw_document_id: string;
    char_start: number;
    char_end: number;
    quote: string | null;
  }>(
    `SELECT section_id, raw_document_id, char_start, char_end, quote FROM page_provenance WHERE page_id = $1`,
    [outcome.pageId!],
  );
  expect(prov.rows.length).toBeGreaterThanOrEqual(1);
  const rawLen = doc.rawBody.length;
  for (const r of prov.rows) {
    expect(typeof r.section_id).toBe("string");
    expect(r.raw_document_id).toBe(doc.id);
    expect(r.char_start >= 0 && r.char_start < r.char_end && r.char_end <= rawLen).toBe(true);
    if (r.quote) expect(r.quote).toBe(doc.rawBody.slice(r.char_start, r.char_end));
  }

  // ④ raw_passthrough 存量页 back-compat:未编译页 body=原文可浏览、entry_kind/compile_status 取列默认。
  const rawSlug = `raw-passthrough-${token}`;
  await putMarkdownPage(admin, {
    sourceId: source.id,
    slug: rawSlug,
    title: `存量原文页 ${token}`,
    body: `# 存量原文\n\n逐字正文 PASSTHROUGH-${token}\n`,
    contentType: "text/markdown",
  });
  const rawPage = await getPage(admin, { sourceId: source.id, slug: rawSlug });
  expect(rawPage.entryKind).toBe("raw_passthrough"); // 存量默认(编译前照常可读)
  expect(rawPage.compileStatus).toBe("uncompiled");
  expect(rawPage.body).toContain("PASSTHROUGH"); // body=原文可浏览

  // ⑤ listPages 亦携带附加结构(008 列表消费)。
  const list = await listPages(admin, { sourceId: source.id });
  const found = list.find((p) => p.slug === outcome.slug);
  expect(found).toBeTruthy();
  expect(found!.entryKind).toBe("source_entry");
  expect((found!.metadata as any).entry.outline.length).toBeGreaterThanOrEqual(1);
});

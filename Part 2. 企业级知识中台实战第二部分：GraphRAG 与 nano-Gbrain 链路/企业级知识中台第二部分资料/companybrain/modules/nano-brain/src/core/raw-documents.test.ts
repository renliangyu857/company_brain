// 014 · T1 · §5.2:原文全文真理来源 + 可寻址分片(AM-1401/1402)。
// 断言口径 = 结构可断结果:raw_documents 行数不翻倍(upsert)/ raw_body 永为原文 /
//   raw_chunks 每片 slice(char_start,char_end)==chunk_text、区间越界=0、覆盖 raw_body 全长无空洞。
// 真 postgres:5432,经 migrateNanoBrainDatabase()。
import { afterAll, beforeAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "../db";
import { migrateNanoBrainDatabase } from "../migrations";
import {
  RAW_CHUNK_CHAR_SIZE,
  getRawDocument,
  listRawChunks,
  persistRawDocument,
} from "./raw-documents";
import { createPublicSource } from "./sources";

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx("admin-am14", true);

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

test("test_am1401_raw_documents_fulltext_persist_and_upsert", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1401-${token}` });
  const externalRef = `scenario/${token}.md`;
  const original = `# 原始资料 ${token}\n\n这是全文第一段。\n\n这是全文第二段,含要点与结论。\n`;

  // 入库 1 文件 → raw_documents 行 =1,raw_body==归一化后原文,content_hash/byte_size/external_ref present。
  const doc = await persistRawDocument({
    sourceId: source.id,
    externalRef,
    title: `原始资料 ${token}`,
    contentType: "text/markdown",
    rawBody: original,
    createdBy: admin.userId,
  });
  expect(doc.rawBody).toBe(original);
  expect(doc.externalRef).toBe(externalRef);
  expect(doc.contentHash.length).toBeGreaterThan(0);
  expect(doc.byteSize).toBe(Buffer.byteLength(original, "utf8"));

  const pool = getNanoBrainPool();
  const countAfterFirst = await pool.query<{ n: string }>(
    `SELECT count(*)::text AS n FROM raw_documents WHERE source_id = $1 AND external_ref = $2`,
    [source.id, externalRef],
  );
  expect(Number(countAfterFirst.rows[0]!.n)).toBe(1);

  // 同 external_ref 重入库 → UNIQUE upsert 命中,行仍 =1(非重复插入)。
  const doc2 = await persistRawDocument({
    sourceId: source.id,
    externalRef,
    title: `原始资料 ${token} (重入)`,
    contentType: "text/markdown",
    rawBody: original,
    createdBy: admin.userId,
  });
  expect(doc2.id).toBe(doc.id);
  const countAfterSecond = await pool.query<{ n: string }>(
    `SELECT count(*)::text AS n FROM raw_documents WHERE source_id = $1 AND external_ref = $2`,
    [source.id, externalRef],
  );
  expect(Number(countAfterSecond.rows[0]!.n)).toBe(1);

  // 编译改写 pages.body 不动 raw_documents.raw_body:建一条 source 内 page 并更新其 body(模拟编译产物落库),
  //   raw_documents.raw_body 仍为原文(两表解耦,原文永不丢)。
  const pageId = randomUUID();
  await pool.query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $7)`,
    [pageId, source.id, `am1401-${token}`, `条目 ${token}`, original, doc.contentHash, admin.userId],
  );
  await pool.query(`UPDATE pages SET body = $2, entry_kind = 'source_entry', compile_status = 'compiled' WHERE id = $1`, [
    pageId,
    `# 编译后条目\n\n## 概览\n编译后的 markdown,非原文逐字。\n`,
  ]);
  const reread = await getRawDocument(doc.id);
  expect(reread?.rawBody).toBe(original); // 原文全文真理来源永不被编译改写。
});

test("test_am1402_raw_chunks_char_offsets_addressable", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1402-${token}` });
  // 构造超过 2 个字符窗口的长正文 → 产 N≥3 片(不依赖魔法数:用导出的 RAW_CHUNK_CHAR_SIZE 计长度)。
  const paragraph = `段落内容-${token}-`.repeat(120); // 远大于单窗口
  const rawBody = `${paragraph}\n\n${paragraph}\n\n${paragraph}`;
  const expectedChunkCount = Math.ceil(rawBody.length / RAW_CHUNK_CHAR_SIZE);
  expect(expectedChunkCount).toBeGreaterThanOrEqual(3); // declared N≥3 片(坐实多片路径,非单片 happy)

  const doc = await persistRawDocument({
    sourceId: source.id,
    externalRef: `scenario/${token}-long.md`,
    title: `长文 ${token}`,
    contentType: "text/markdown",
    rawBody,
    createdBy: admin.userId,
  });

  const chunks = await listRawChunks(doc.id);
  expect(chunks.length).toBe(expectedChunkCount);

  // ① 每片 char 偏移真可寻址:raw_body.slice(char_start,char_end)==chunk_text(命中 = N)。
  // ② 区间越界条数 = 0:0 ≤ char_start < char_end ≤ length(raw_body)。
  // ③ 片序连续(UNIQUE(raw_document_id, chunk_index))且覆盖全文无空洞。
  let addressableHits = 0;
  let outOfRange = 0;
  let prevEnd = 0;
  for (let i = 0; i < chunks.length; i++) {
    const c = chunks[i]!;
    if (doc.rawBody.slice(c.charStart, c.charEnd) === c.chunkText) addressableHits += 1;
    if (!(c.charStart >= 0 && c.charStart < c.charEnd && c.charEnd <= doc.rawBody.length)) outOfRange += 1;
    expect(c.chunkIndex).toBe(i); // 片序连续无缺口
    expect(c.charStart).toBe(prevEnd); // 首尾相接无空洞、无重叠
    prevEnd = c.charEnd;
  }
  expect(addressableHits).toBe(chunks.length); // 可寻址命中 = N
  expect(outOfRange).toBe(0); // 越界条数 = 0
  expect(chunks[0]!.charStart).toBe(0); // 从文首起
  expect(prevEnd).toBe(doc.rawBody.length); // 覆盖 raw_body 全长(末片到文末,无空洞)
});

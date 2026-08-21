// 015 · Gbrain 知识网络 · T3 · 页面版本历史(N-7)验收考卷(AM-1513/1514,冻结 0938613a)。
// 断言口径 = 结构可断结果(page_versions.version_no 单调 + 行数 + audit_logs 行数 + body 复算),真 postgres:5432。
//   AM-1513:更新即留版本(事务内先快照后写)+ 空更新幂等(同 content_hash 不产版本)+ 并发不丢版本(version_no 单调不重不跳空)。
//   AM-1514:diff 可比两版本 + 非破坏式回滚(追加 version_no=max+1、中间版本存活、当前 body==vK、写 audit_logs)。
import { afterAll, beforeAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "../db";
import { migrateNanoBrainDatabase } from "../migrations";
import { createPublicSource } from "./sources";
import { getPage, putMarkdownPage } from "./pages";
import {
  diffPageVersions,
  getPageVersion,
  listPageVersions,
  PAGE_VERSION_ROLLBACK_ACTION,
  rollbackPageToVersion,
} from "./page-versions";

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const admin = ctx("admin-am15-versions", true);

beforeAll(async () => {
  await migrateNanoBrainDatabase();
});
afterAll(async () => {
  await closeNanoBrainPool();
});

function md(title: string, lines: string[]): string {
  return `# ${title}\n\n${lines.join("\n")}\n`;
}

async function versionRows(pageId: string): Promise<{ version_no: number; body: string }[]> {
  const res = await getNanoBrainPool().query<{ version_no: number; body: string }>(
    `SELECT version_no, body FROM page_versions WHERE page_id = $1 ORDER BY version_no ASC`,
    [pageId],
  );
  return res.rows.map((r) => ({ version_no: Number(r.version_no), body: r.body }));
}

// ─────────────────────────────────────────────────────────────────────────────
// AM-1513 · 更新即留版本 + 空更新幂等 + 并发不丢版本(组合维度:N>1 版本多条 / 幂等 / 并发)。
// ─────────────────────────────────────────────────────────────────────────────
test("test_am1513_update_versions_idempotent_and_concurrent", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1513-${token}` });
  const slug = `versioned-${token}`;

  // ── ① 首次创建落 version_no=1(首个版本 = 创建内容)。
  const created = await putMarkdownPage(admin, {
    sourceId: source.id,
    slug,
    title: `条目 ${token}`,
    body: md(`条目 ${token}`, [`创建正文 v1 ${token}`]),
    contentType: "text/markdown",
  });
  const pageId = created.id;

  // ── ② 连续 3 次有效更新(body 变更)→ version_no 严格单调、每版留痕。
  const bodies = [
    md(`条目 ${token}`, [`更新正文 v2 ${token}`, "追加一行"]),
    md(`条目 ${token}`, [`更新正文 v3 ${token}`, "追加一行", "再追加一行"]),
    md(`条目 ${token}`, [`更新正文 v4 ${token}`]),
  ];
  for (const body of bodies) {
    await putMarkdownPage(admin, { sourceId: source.id, slug, title: `条目 ${token}`, body, contentType: "text/markdown" });
  }

  // 更新即留版本:创建 v1 + 3 次有效更新 = 4 个版本,version_no 严格单调递增、无重复、无跳空。
  let rows = await versionRows(pageId);
  expect(rows.length).toBe(4);
  const seq = rows.map((r) => r.version_no);
  expect(seq).toEqual([1, 2, 3, 4]); // 单调递增,从 1 起,无跳空
  expect(new Set(seq).size).toBe(seq.length); // 无重复
  for (let k = 1; k < seq.length; k += 1) {
    expect(seq[k]).toBeGreaterThan(seq[k - 1]); // 严格单调
  }
  // 每版内容留痕(4 个 body 互不相同 = 每次有效更新都被独立快照)。
  expect(new Set(rows.map((r) => r.body)).size).toBe(4);
  // listPageVersions 契约:降序最新在前,携带 version_no/edited_by/created_at。
  const history = await listPageVersions(admin, { sourceId: source.id, slug });
  expect(history.map((v) => v.versionNo)).toEqual([4, 3, 2, 1]);
  for (const v of history) {
    expect(v.editedBy).toBe(admin.userId);
    expect(v.createdAt instanceof Date).toBe(true);
  }

  // ── ③ 空更新幂等:content_hash 无变化(重复保存最后一版 body)→ 不产生新版本。
  const lastBody = bodies[bodies.length - 1];
  await putMarkdownPage(admin, { sourceId: source.id, slug, title: `条目 ${token}`, body: lastBody, contentType: "text/markdown" });
  await putMarkdownPage(admin, { sourceId: source.id, slug, title: `条目 ${token}`, body: lastBody, contentType: "text/markdown" });
  rows = await versionRows(pageId);
  expect(rows.length).toBe(4); // 空更新不增版本(幂等)

  // ── ④ 并发编辑同条目:两次并发有效更新 → 两版本都留痕、version_no 单调不重不跳空、不丢版本。
  const beforeConcurrent = rows.length; // 4
  const concurrentBodies = [
    md(`条目 ${token}`, [`并发更新 A ${token}`]),
    md(`条目 ${token}`, [`并发更新 B ${token}`, "并发第二行"]),
  ];
  await Promise.all(
    concurrentBodies.map((body) =>
      putMarkdownPage(admin, { sourceId: source.id, slug, title: `条目 ${token}`, body, contentType: "text/markdown" }),
    ),
  );
  rows = await versionRows(pageId);
  // 两个并发版本都留痕(丢版本数=0):行数 = 4 + 2 = 6。
  expect(rows.length).toBe(beforeConcurrent + 2);
  const seq2 = rows.map((r) => r.version_no);
  expect(seq2).toEqual([1, 2, 3, 4, 5, 6]); // version_no 单调递增无跳空
  expect(new Set(seq2).size).toBe(seq2.length); // 无重复(并发未撞版本号)
  // 两条并发提交的内容都被独立快照到版本表(不因并发丢其一)。
  const versionBodies = new Set(rows.map((r) => r.body));
  for (const body of concurrentBodies) {
    const normalized = body.replace(/\r\n/g, "\n").replace(/\r/g, "\n").trimEnd() + "\n";
    expect(versionBodies.has(normalized)).toBe(true);
  }
}, 60000);

// ─────────────────────────────────────────────────────────────────────────────
// AM-1514 · diff 查看 + 非破坏式回滚(追加新版本,中间存活,当前 body==vK,写 audit)。
// ─────────────────────────────────────────────────────────────────────────────
test("test_am1514_diff_and_nondestructive_rollback", async () => {
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(admin, { name: `am1514-${token}` });
  const slug = `rollback-${token}`;

  // 造 3 版:v1(创建) → v2 → v3。
  const v1Body = md(`回滚样例 ${token}`, [`原始正文 ${token}`, "共同行 X", "共同行 Y"]);
  const v2Body = md(`回滚样例 ${token}`, [`第二版正文 ${token}`, "共同行 X", "共同行 Y", "新增行 Z"]);
  const v3Body = md(`回滚样例 ${token}`, [`第三版正文 ${token}`, "共同行 X"]);

  const page = await putMarkdownPage(admin, { sourceId: source.id, slug, title: `回滚样例 ${token}`, body: v1Body, contentType: "text/markdown" });
  const pageId = page.id;
  await putMarkdownPage(admin, { sourceId: source.id, slug, title: `回滚样例 ${token}`, body: v2Body, contentType: "text/markdown" });
  await putMarkdownPage(admin, { sourceId: source.id, slug, title: `回滚样例 ${token}`, body: v3Body, contentType: "text/markdown" });

  const before = await versionRows(pageId);
  expect(before.map((r) => r.version_no)).toEqual([1, 2, 3]);
  const maxBefore = before[before.length - 1].version_no; // 3

  // ① 取某版本全文(可查看 / diff 输入)。
  const v1 = await getPageVersion(admin, { sourceId: source.id, slug, versionNo: 1 });
  const v3 = await getPageVersion(admin, { sourceId: source.id, slug, versionNo: 3 });
  expect(v1.versionNo).toBe(1);
  expect(v3.versionNo).toBe(3);
  expect(v1.body).not.toBe(v3.body);

  // ② diff 可比两版本:产出增删行 + 计数(v1→v3 有真实差异)。
  const diff = await diffPageVersions(admin, { sourceId: source.id, slug, fromVersion: 1, toVersion: 3 });
  expect(diff.fromVersion).toBe(1);
  expect(diff.toVersion).toBe(3);
  expect(diff.lines.length).toBeGreaterThan(0);
  expect(diff.addedCount + diff.removedCount).toBeGreaterThan(0); // 两版本内容确有差异
  // 共同行 X 作为 context 行保留(diff 正确对齐,非整体替换)。
  expect(diff.lines.some((l) => l.type === "context" && l.text === "共同行 X")).toBe(true);

  // ③ 非破坏式回滚到 v1:追加新版本(version_no=max+1)、不删中间版本、当前 body==v1。
  const result = await rollbackPageToVersion(admin, { sourceId: source.id, slug, targetVersion: 1 });
  expect(result.targetVersion).toBe(1);
  expect(result.newVersion.versionNo).toBe(maxBefore + 1); // 4 = 追加,单调递增不倒退
  expect(result.newVersion.editReason).toBe("回滚自 v1");
  expect(result.newVersion.body).toBe(v1.body); // 新版内容 == vK

  // 中间版本存活(行数不减):回滚前的 v1/v2/v3 三行仍在 + 新追加 v4 = 共 4 行。
  const after = await versionRows(pageId);
  expect(after.map((r) => r.version_no)).toEqual([1, 2, 3, 4]);
  for (const b of before) {
    const still = after.find((r) => r.version_no === b.version_no);
    expect(still).toBeTruthy();
    expect(still!.body).toBe(b.body); // 中间版本内容未被篡改(非破坏)
  }

  // 当前活跃 body == 目标 vK body(回滚生效)。
  const current = await getPage(admin, { sourceId: source.id, slug });
  expect(current.body).toBe(v1.body);

  // ④ 回滚写 audit_logs 一行(action=page_version.rollback,指向该 page)。
  const audit = await getNanoBrainPool().query<{ count: string; next_status: string; review_comment: string }>(
    `SELECT next_status, review_comment FROM audit_logs WHERE target_id = $1 AND action = $2`,
    [pageId, PAGE_VERSION_ROLLBACK_ACTION],
  );
  expect(audit.rows.length).toBe(1);
  expect(audit.rows[0].next_status).toBe(String(maxBefore + 1));
  expect(audit.rows[0].review_comment).toBe("回滚自 v1");
});

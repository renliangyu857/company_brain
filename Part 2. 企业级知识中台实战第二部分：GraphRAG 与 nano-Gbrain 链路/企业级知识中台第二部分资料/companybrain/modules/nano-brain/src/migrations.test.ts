// 004 · T0 前置底座冒烟:证明 nano-brain bun test 底座可跑 + facts 检索列迁移生效(FR-160)。
// 这是 nano 半壁(AM-401/402/403/404/409/414)的落地基座——nano 此前 0 测试文件。
import { afterAll, expect, test } from "bun:test";
import { randomUUID } from "node:crypto";
import type { UserContext } from "@ff/contracts";
import { closeNanoBrainPool, getNanoBrainPool } from "./db";
import { migrateNanoBrainDatabase } from "./migrations";
import { getPage } from "./core/pages";
import { createPublicSource } from "./core/sources";
import { DREAM_PHASES, isDreamPhase } from "./core/dream/types";

afterAll(async () => {
  await closeNanoBrainPool();
});

test("test_t0_facts_retrieval_columns_migrated", async () => {
  await migrateNanoBrainDatabase();
  const pool = getNanoBrainPool();
  const { rows } = await pool.query<{ column_name: string; is_nullable: string; column_default: string | null }>(
    `SELECT column_name, is_nullable, column_default
       FROM information_schema.columns
      WHERE table_name = 'facts' AND column_name = ANY($1)`,
    [["embedding", "embedding_model", "retrievable"]],
  );
  const byName = new Map(rows.map((r) => [r.column_name, r]));
  // 三列均存在。
  expect(byName.has("embedding")).toBe(true);
  expect(byName.has("embedding_model")).toBe(true);
  expect(byName.has("retrievable")).toBe(true);
  // embedding 可空(嵌入失败不回滚 fact 结构化入库,待补)。
  expect(byName.get("embedding")?.is_nullable).toBe("YES");
  // retrievable 非空 + 默认 false(存量 fact 待补嵌,初值不可检索)。
  expect(byName.get("retrievable")?.is_nullable).toBe("NO");
  expect(byName.get("retrievable")?.column_default).toContain("false");
});

function ctx(userId: string, isAdmin: boolean): UserContext {
  return { userId, username: userId, isAdmin };
}
const am14Admin = ctx("admin-migrations-am14", true);
const am15Admin = ctx("admin-migrations-am15", true);

// 015 · AM-1501 helper:直插一条 approved fact(fact_conflicts.fact_id_a/b FK facts 载体)。
async function insertApprovedFactRaw(
  pool: ReturnType<typeof getNanoBrainPool>,
  sourceId: string,
  opts: { entitySlug: string; fact: string },
): Promise<string> {
  const submissionId = randomUUID();
  await pool.query(
    `INSERT INTO fact_submissions (id, target_source_id, submitted_by, raw_claim)
     VALUES ($1, $2, $3, $4)`,
    [submissionId, sourceId, "am1501-submitter", opts.fact],
  );
  const factId = randomUUID();
  await pool.query(
    `INSERT INTO facts (id, source_id, submission_id, entity_slug, fact, kind, confidence, notability, approved_by)
     VALUES ($1, $2, $3, $4, $5, 'fact', 0.9, 'high', 'am1501-approver')`,
    [factId, sourceId, submissionId, opts.entitySlug, opts.fact],
  );
  return factId;
}

// 014 · AM-1403 · FR-362 · §5.2:pages 升级四列 + CHECK 生效 + 存量直通迁 raw_passthrough。
test("test_am1403_pages_upgrade_columns_and_backcompat", async () => {
  await migrateNanoBrainDatabase();
  const pool = getNanoBrainPool();

  // ① 四列 present(entry_kind/compile_status/compile_version/granularity)。
  const { rows: cols } = await pool.query<{ column_name: string; column_default: string | null }>(
    `SELECT column_name, column_default FROM information_schema.columns
       WHERE table_name = 'pages' AND column_name = ANY($1)`,
    [["entry_kind", "compile_status", "compile_version", "granularity"]],
  );
  const byName = new Map(cols.map((r) => [r.column_name, r]));
  expect(byName.has("entry_kind")).toBe(true);
  expect(byName.has("compile_status")).toBe(true);
  expect(byName.has("compile_version")).toBe(true);
  expect(byName.has("granularity")).toBe(true);
  // 默认值 = back-compat 直通语义:存量逐字页自动填 raw_passthrough / uncompiled。
  expect(byName.get("entry_kind")?.column_default).toContain("raw_passthrough");
  expect(byName.get("compile_status")?.column_default).toContain("uncompiled");

  // ② 存量逐字页(不显式给 entry_kind/compile_status)→ 默认 raw_passthrough/uncompiled + 编译前可读 body=原文。
  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(am14Admin, { name: `am1403-${token}` });
  const slug = `am1403-${token}`;
  const originalBody = `# 存量逐字页 ${token}\n\n这是编译前的原文正文。\n`;
  const pageId = randomUUID();
  await pool.query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $7)`,
    [pageId, source.id, slug, `存量页 ${token}`, originalBody, `hash-${token}`, am14Admin.userId],
  );
  const { rows: defaults } = await pool.query<{ entry_kind: string; compile_status: string }>(
    `SELECT entry_kind, compile_status FROM pages WHERE id = $1`,
    [pageId],
  );
  expect(defaults[0]!.entry_kind).toBe("raw_passthrough");
  expect(defaults[0]!.compile_status).toBe("uncompiled");
  // raw_passthrough 页编译前 getPage 返回 body=原文(008 契约不破)。
  const page = await getPage(am14Admin, { sourceId: source.id, slug });
  expect(page.body).toBe(originalBody);

  // ③ 非法 compile_status 值 INSERT 被 CHECK 拒(约束命中)。
  let checkRejected = false;
  try {
    await pool.query(
      `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by, compile_status)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $7, 'bogus_status')`,
      [randomUUID(), source.id, `am1403-bad-${token}`, `坏页 ${token}`, "x", `h-${token}`, am14Admin.userId],
    );
  } catch (error) {
    checkRejected = true;
  }
  expect(checkRejected).toBe(true);

  // 非法 entry_kind 亦被 CHECK 拒。
  let entryKindRejected = false;
  try {
    await pool.query(
      `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by, entry_kind)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $7, 'bogus_kind')`,
      [randomUUID(), source.id, `am1403-bad2-${token}`, `坏页2 ${token}`, "x", `h2-${token}`, am14Admin.userId],
    );
  } catch (error) {
    entryKindRejected = true;
  }
  expect(entryKindRejected).toBe(true);
});

// 014 · AM-1404 · FR-367 · §5.1:dream 相位 CHECK 放开 compile + DREAM_PHASES 常量含 compile。
test("test_am1404_dream_phase_check_allows_compile", async () => {
  await migrateNanoBrainDatabase();
  const pool = getNanoBrainPool();

  // DREAM_PHASES 常量含 compile;isDreamPhase('compile')===true。
  expect(DREAM_PHASES).toContain("compile");
  expect(isDreamPhase("compile")).toBe(true);

  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(am14Admin, { name: `am1404-${token}` });

  // dream_run 母行(public_source 形状),供 dream_phase_runs FK。
  const runId = randomUUID();
  await pool.query(
    `INSERT INTO dream_runs (id, target_type, target_source_id, target_user_id, triggered_by)
     VALUES ($1, 'public_source', $2, NULL, 'system')`,
    [runId, source.id],
  );

  // phase='compile' 插入 dream_phase_runs 成功(CHECK 拒 = 0)。
  const compilePhaseId = randomUUID();
  await pool.query(
    `INSERT INTO dream_phase_runs (id, run_id, phase) VALUES ($1, $2, 'compile')`,
    [compilePhaseId, runId],
  );
  const { rows: inserted } = await pool.query<{ phase: string }>(
    `SELECT phase FROM dream_phase_runs WHERE id = $1`,
    [compilePhaseId],
  );
  expect(inserted[0]!.phase).toBe("compile");

  // 既有 4 相位仍合法(不被破坏)——逐一插入不被 CHECK 拒。
  const legacyPhases = ["extract_links", "refresh_embeddings", "health_check", "review_queue_summary"] as const;
  for (const phase of legacyPhases) {
    await pool.query(`INSERT INTO dream_phase_runs (id, run_id, phase) VALUES ($1, $2, $3)`, [randomUUID(), runId, phase]);
    expect(isDreamPhase(phase)).toBe(true);
  }

  // page_dream_state.phase CHECK 亦放开 compile(需 page FK)。
  const pageId = randomUUID();
  await pool.query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $7)`,
    [pageId, source.id, `am1404-${token}`, `页 ${token}`, "正文", `h-${token}`, am14Admin.userId],
  );
  await pool.query(
    `INSERT INTO page_dream_state (source_id, page_id, phase, phase_version, content_hash)
     VALUES ($1, $2, 'compile', 'compile.v1', $3)`,
    [source.id, pageId, `h-${token}`],
  );
  const { rows: pds } = await pool.query<{ phase: string }>(
    `SELECT phase FROM page_dream_state WHERE page_id = $1 AND phase = 'compile'`,
    [pageId],
  );
  expect(pds[0]!.phase).toBe("compile");

  // 非法相位仍被 CHECK 拒(值域未被整体放开)。
  let rejected = false;
  try {
    await pool.query(`INSERT INTO dream_phase_runs (id, run_id, phase) VALUES ($1, $2, 'bogus_phase')`, [randomUUID(), runId]);
  } catch (error) {
    rejected = true;
  }
  expect(rejected).toBe(true);
});

// 015 · AM-1501 · FR-380/384/392/396 · §5 · §11:
//   知识网络四项 schema 迁移(links.origin / link_suppressions / page_versions / fact_conflicts),幂等可回滚。
test("test_am1501_network_schema_migrations_idempotent", async () => {
  // 幂等:迁移二次运行不抛(ADD COLUMN/CREATE TABLE IF NOT EXISTS + 命名 CHECK DROP+ADD)。
  await migrateNanoBrainDatabase();
  await migrateNanoBrainDatabase();
  const pool = getNanoBrainPool();

  const token = randomUUID().slice(0, 8);
  const source = await createPublicSource(am15Admin, { name: `am1501-${token}` });

  // links/page_versions FK 载体:两页。
  const pageAId = randomUUID();
  const pageBId = randomUUID();
  const slugA = `am1501-a-${token}`;
  const slugB = `am1501-b-${token}`;
  await pool.query(
    `INSERT INTO pages (id, source_id, slug, title, body, content_hash, created_by, updated_by)
     VALUES ($1, $2, $3, $4, $5, $6, $7, $7), ($8, $2, $9, $10, $11, $12, $7, $7)`,
    [
      pageAId, source.id, slugA, `页A ${token}`, "正文A", `hA-${token}`, am15Admin.userId,
      pageBId, slugB, `页B ${token}`, "正文B", `hB-${token}`,
    ],
  );

  // ── ① links.origin:列 present + NOT NULL + 默认 'manual' + CHECK + 索引 ──
  const { rows: originCol } = await pool.query<{ is_nullable: string; column_default: string | null }>(
    `SELECT is_nullable, column_default FROM information_schema.columns
       WHERE table_name = 'links' AND column_name = 'origin'`,
  );
  expect(originCol.length).toBe(1); // origin 列 present
  expect(originCol[0]!.is_nullable).toBe("NO"); // NOT NULL
  expect(originCol[0]!.column_default).toContain("manual"); // 默认 manual(既有链回填)

  // 既有链(不显式给 origin)→ 默认回填 origin='manual'。
  const linkManualId = randomUUID();
  await pool.query(
    `INSERT INTO links (id, source_id, from_page_id, from_slug, to_slug, link_type, created_by)
     VALUES ($1, $2, $3, $4, $5, 'mentions', $6)`,
    [linkManualId, source.id, pageAId, slugA, slugB, am15Admin.userId],
  );
  const { rows: backfilled } = await pool.query<{ origin: string }>(
    `SELECT origin FROM links WHERE id = $1`,
    [linkManualId],
  );
  expect(backfilled[0]!.origin).toBe("manual");

  // auto/suggested 合法值可入。
  for (const origin of ["auto", "suggested"] as const) {
    await pool.query(
      `INSERT INTO links (id, source_id, from_page_id, from_slug, to_slug, link_type, created_by, origin)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $8)`,
      [randomUUID(), source.id, pageAId, slugA, slugB, `mt-${origin}`, am15Admin.userId, origin],
    );
  }

  // 非法 origin 值 INSERT 被 CHECK 拒。
  let originRejected = false;
  try {
    await pool.query(
      `INSERT INTO links (id, source_id, from_page_id, from_slug, to_slug, link_type, created_by, origin)
       VALUES ($1, $2, $3, $4, $5, 'bogus_mt', $6, 'bogus_origin')`,
      [randomUUID(), source.id, pageAId, slugA, slugB, am15Admin.userId],
    );
  } catch {
    originRejected = true;
  }
  expect(originRejected).toBe(true);

  // 索引 idx_links_origin present。
  const { rows: linksIdx } = await pool.query<{ indexname: string }>(
    `SELECT indexname FROM pg_indexes WHERE tablename = 'links' AND indexname = 'idx_links_origin'`,
  );
  expect(linksIdx.length).toBe(1);

  // ── ② link_suppressions:表 present(列全)+ 四元组唯一约束生效 ──
  const { rows: supCols } = await pool.query<{ column_name: string }>(
    `SELECT column_name FROM information_schema.columns WHERE table_name = 'link_suppressions'`,
  );
  const supColSet = new Set(supCols.map((r) => r.column_name));
  for (const c of ["source_id", "from_slug", "to_slug", "link_type", "suppressed_by", "suppressed_at"]) {
    expect(supColSet.has(c)).toBe(true);
  }
  await pool.query(
    `INSERT INTO link_suppressions (id, source_id, from_slug, to_slug, link_type, suppressed_by)
     VALUES ($1, $2, $3, $4, 'related', $5)`,
    [randomUUID(), source.id, slugA, slugB, am15Admin.userId],
  );
  // 同四元组重复登记 → 唯一约束拒。
  let supDupRejected = false;
  try {
    await pool.query(
      `INSERT INTO link_suppressions (id, source_id, from_slug, to_slug, link_type, suppressed_by)
       VALUES ($1, $2, $3, $4, 'related', $5)`,
      [randomUUID(), source.id, slugA, slugB, am15Admin.userId],
    );
  } catch {
    supDupRejected = true;
  }
  expect(supDupRejected).toBe(true);

  // ── ③ page_versions:表 present(列全,edit_reason 可空)+ UNIQUE(page_id,version_no) + 索引 ──
  const { rows: pvCols } = await pool.query<{ column_name: string; is_nullable: string }>(
    `SELECT column_name, is_nullable FROM information_schema.columns WHERE table_name = 'page_versions'`,
  );
  const pvByName = new Map(pvCols.map((r) => [r.column_name, r]));
  for (const c of ["id", "page_id", "source_id", "version_no", "title", "body", "content_hash", "edited_by", "edit_reason", "created_at"]) {
    expect(pvByName.has(c)).toBe(true);
  }
  expect(pvByName.get("edit_reason")!.is_nullable).toBe("YES"); // edit_reason NULL 允许
  await pool.query(
    `INSERT INTO page_versions (id, page_id, source_id, version_no, title, body, content_hash, edited_by)
     VALUES ($1, $2, $3, 1, $4, $5, $6, $7)`,
    [randomUUID(), pageAId, source.id, `页A ${token}`, "正文A", `hA-${token}`, am15Admin.userId],
  );
  // 同 (page_id, version_no) 重复 → 唯一约束拒(防并发丢版本/跳错)。
  let pvDupRejected = false;
  try {
    await pool.query(
      `INSERT INTO page_versions (id, page_id, source_id, version_no, title, body, content_hash, edited_by)
       VALUES ($1, $2, $3, 1, $4, $5, $6, $7)`,
      [randomUUID(), pageAId, source.id, `页A ${token}`, "正文A2", `hA2-${token}`, am15Admin.userId],
    );
  } catch {
    pvDupRejected = true;
  }
  expect(pvDupRejected).toBe(true);
  const { rows: pvIdx } = await pool.query<{ indexname: string }>(
    `SELECT indexname FROM pg_indexes WHERE tablename = 'page_versions' AND indexname = 'idx_page_versions_page_version'`,
  );
  expect(pvIdx.length).toBe(1);

  // ── ④ fact_conflicts:表 present(列全)+ status CHECK + 防同一对重复登记唯一约束 ──
  const { rows: fcCols } = await pool.query<{ column_name: string }>(
    `SELECT column_name FROM information_schema.columns WHERE table_name = 'fact_conflicts'`,
  );
  const fcColSet = new Set(fcCols.map((r) => r.column_name));
  for (const c of ["id", "source_id", "entity_slug", "claim_metric", "claim_period", "fact_id_a", "fact_id_b", "detected_at", "status", "resolved_by", "resolution_note"]) {
    expect(fcColSet.has(c)).toBe(true);
  }
  const factA = await insertApprovedFactRaw(pool, source.id, { entitySlug: `ent-${token}`, fact: "营收 8 亿" });
  const factB = await insertApprovedFactRaw(pool, source.id, { entitySlug: `ent-${token}`, fact: "营收 12 亿" });
  await pool.query(
    `INSERT INTO fact_conflicts (id, source_id, entity_slug, claim_metric, claim_period, fact_id_a, fact_id_b, status)
     VALUES ($1, $2, $3, 'revenue', '2024', $4, $5, 'open')`,
    [randomUUID(), source.id, `ent-${token}`, factA, factB],
  );
  // 非法 status 值被 CHECK 拒。
  let fcStatusRejected = false;
  try {
    await pool.query(
      `INSERT INTO fact_conflicts (id, source_id, fact_id_a, fact_id_b, status)
       VALUES ($1, $2, $3, $4, 'bogus_status')`,
      [randomUUID(), source.id, factA, factB],
    );
  } catch {
    fcStatusRejected = true;
  }
  expect(fcStatusRejected).toBe(true);
  // 同一对重复登记 → 唯一约束拒(重跑检测/sweep 幂等)。
  let fcDupRejected = false;
  try {
    await pool.query(
      `INSERT INTO fact_conflicts (id, source_id, fact_id_a, fact_id_b, status)
       VALUES ($1, $2, $3, $4, 'open')`,
      [randomUUID(), source.id, factA, factB],
    );
  } catch {
    fcDupRejected = true;
  }
  expect(fcDupRejected).toBe(true);
});

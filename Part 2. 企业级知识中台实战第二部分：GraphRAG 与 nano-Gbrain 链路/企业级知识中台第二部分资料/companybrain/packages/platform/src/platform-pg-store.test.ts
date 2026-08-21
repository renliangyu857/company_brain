import { afterAll, beforeAll, describe, expect, test } from "bun:test";
import pg from "pg";

import { loadDbFromPg, saveDbToPg, truncateAllPg } from "./platform-pg-store";
import { migratePlatformDatabase, closePlatformPool } from "./index";

/**
 * P12 Phase 1 T1b-1 行为等价硬证明：PlatformDb ↔ PG 往返恒等。
 * save → load 必须得回 JSON 归一后一字不差的对象（含数组序、嵌套 messages/spans/moduleReferences、单例配置）。
 * 用隔离探测库（唯一命名，跑完即删，不碰真实库）。无 POSTGRES_ADMIN_URL 时跳过。
 */
const { Client } = pg;
const ADMIN_URL = process.env.POSTGRES_ADMIN_URL;
const PROBE_DB = "ff_platform_pg_store_test";

function probeUrl(): string {
  const u = new URL(ADMIN_URL as string);
  u.pathname = "/" + PROBE_DB;
  return u.toString();
}

// JSON 归一（模拟 save 的 JSON.stringify + load 的 JSONB 解析：丢 undefined 等），作为往返期望基线。
function jsonNorm<T>(v: T): T {
  return JSON.parse(JSON.stringify(v));
}

const richDb = {
  scenarios: [
    { id: "sc-1", ownerUserId: "u1", organizationId: "org1", visibility: "team", status: "ready", templateId: "t1", createdAt: "2026-01-01T00:00:00.000Z", updatedAt: "2026-01-02T00:00:00.000Z", teamIds: ["a", "b"], accessControl: { scope: "team", teamIds: ["a"] } },
    { id: "sc-2", ownerUserId: "u2", visibility: "private", status: "processing", templateId: "t2", createdAt: "2026-01-03T00:00:00.000Z", updatedAt: "2026-01-03T00:00:00.000Z" },
  ],
  tasks: [
    { id: "tk-1", scenarioId: "sc-1", ownerUserId: "u1", status: "ready", kind: "知识入库", createdAt: "2026-01-01T00:00:00.000Z", updatedAtIso: "2026-01-02T00:00:00.000Z", nextActions: ["x", "y"] },
  ],
  files: [{ id: "f-1", scenarioId: "sc-1", uploadedAt: "2026-01-01T00:00:00.000Z", parsedArtifactIds: ["pa-1"], knowledgeObjectIds: [] }],
  parsedArtifacts: [{ id: "pa-1", scenarioId: "sc-1", sourceFileId: "f-1", ragEngine: "Naive RAG", createdAt: "2026-01-01T00:00:00.000Z", content: "abc" }],
  knowledgeObjects: [
    { id: "ko-1", scenarioId: "sc-1", sourceFileId: "f-1", ragEngine: "Gbrain", kind: "knowledge_page", createdAt: "2026-01-01T00:00:00.000Z",
      moduleReferences: [{ id: "mr-nested", scenarioId: "sc-1", engine: "Gbrain", objectId: "obj-1" }] },
  ],
  moduleReferences: [{ id: "mr-1", scenarioId: "sc-1", sourceFileId: "f-1", engine: "Gbrain", objectId: "obj-1", status: "ready", createdAt: "2026-01-01T00:00:00.000Z" }],
  chatSessions: [
    { id: "gs-1", ownerUserId: "u1", scope: "company", createdAt: "2026-01-01T00:00:00.000Z", updatedAt: "2026-01-05T00:00:00.000Z",
      messages: [
        { id: "m1", role: "user", content: "hi", createdAt: "2026-01-01T00:00:00.000Z" },
        { id: "m2", role: "assistant", content: "yo", createdAt: "2026-01-01T00:00:01.000Z", citations: [{ knowledgeObjectId: "ko-1", excerpt: "e" }] },
      ] },
  ],
  scenarioChatSessions: [
    { id: "ss-1", scenarioId: "sc-1", ownerUserId: "u1", createdAt: "2026-01-01T00:00:00.000Z", updatedAt: "2026-01-04T00:00:00.000Z",
      messages: [{ id: "sm1", role: "user", content: "q", createdAt: "2026-01-01T00:00:00.000Z" }] },
  ],
  templates: [{ id: "tpl-1", state: "official", source: "official", createdAt: "2026-01-01T00:00:00.000Z", updatedAt: "2026-01-01T00:00:00.000Z" }],
  auditEvents: [
    { id: "ae-1", actor: "admin", createdAt: "2026-01-01T00:00:00.000Z" },
    { id: "ae-2", actor: "admin", createdAt: "2026-01-02T00:00:00.000Z" },
    { id: "ae-3", actor: "u1", createdAt: "2026-01-03T00:00:00.000Z" },
  ],
  traces: [
    { id: "tr-1", kind: "global_chat", userId: "u1", success: true, createdAt: "2026-01-01T00:00:00.000Z",
      spans: [{ kind: "RETRIEVER", label: "r", latencyMs: 10 }, { kind: "LLM", label: "l", latencyMs: 20, totalTokens: 5 }] },
  ],
  runtimeConfig: { rerankTopN: 8, rerankMinScore: 0.3 },
  engineRetrievalConfig: { Gbrain: { topK: 5 }, "Naive RAG": { topK: 10, minScore: 0.2 } },
};

const maybe = ADMIN_URL ? describe : describe.skip;

maybe("PlatformDb ↔ PG 往返恒等（T1b-1）", () => {
  beforeAll(async () => {
    const admin = new Client({ connectionString: ADMIN_URL });
    await admin.connect();
    await admin.query(`DROP DATABASE IF EXISTS ${PROBE_DB}`);
    await admin.query(`CREATE DATABASE ${PROBE_DB}`);
    await admin.end();
    process.env.PLATFORM_DATABASE_URL = probeUrl();
    await migratePlatformDatabase();
  });

  afterAll(async () => {
    await closePlatformPool();
    const admin = new Client({ connectionString: ADMIN_URL });
    await admin.connect();
    await admin.query(`DROP DATABASE IF EXISTS ${PROBE_DB}`);
    await admin.end();
  });

  test("空库 load 得到全空集合", async () => {
    await truncateAllPg();
    const loaded = await loadDbFromPg();
    for (const key of ["scenarios", "tasks", "files", "parsedArtifacts", "knowledgeObjects", "moduleReferences", "chatSessions", "scenarioChatSessions", "templates", "auditEvents", "traces"]) {
      expect(loaded[key]).toEqual([]);
    }
    expect(loaded.runtimeConfig).toBeUndefined();
    expect(loaded.engineRetrievalConfig).toBeUndefined();
  });

  test("富数据 save → load 逐集合恒等（含嵌套、单例）", async () => {
    await saveDbToPg(richDb);
    const loaded = await loadDbFromPg();
    const expected = jsonNorm(richDb);
    for (const key of Object.keys(expected)) {
      expect(loaded[key]).toEqual((expected as Record<string, unknown>)[key]);
    }
  });

  test("整对象 save → load 完全恒等（一次 deep-equal）", async () => {
    await saveDbToPg(richDb);
    const loaded = await loadDbFromPg();
    expect(loaded).toEqual(jsonNorm(richDb));
  });

  test("数组顺序保持（ord）：打乱 auditEvents 顺序仍按写入序还原", async () => {
    const shuffled = { ...richDb, auditEvents: [richDb.auditEvents[2], richDb.auditEvents[0], richDb.auditEvents[1]] };
    await saveDbToPg(shuffled);
    const loaded = await loadDbFromPg();
    expect((loaded.auditEvents as Array<{ id: string }>).map((e) => e.id)).toEqual(["ae-3", "ae-1", "ae-2"]);
  });

  test("覆盖写：第二次 save 全表替换，不残留上一次的行", async () => {
    await saveDbToPg(richDb);
    await saveDbToPg({ scenarios: [{ id: "only-1" }], auditEvents: [] });
    const loaded = await loadDbFromPg();
    expect((loaded.scenarios as Array<{ id: string }>).map((e) => e.id)).toEqual(["only-1"]);
    expect(loaded.auditEvents).toEqual([]);
    expect(loaded.tasks).toEqual([]);
  });
});

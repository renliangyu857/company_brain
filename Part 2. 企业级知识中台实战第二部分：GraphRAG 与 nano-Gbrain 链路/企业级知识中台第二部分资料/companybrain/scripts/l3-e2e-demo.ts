// scripts/l3-e2e-demo.ts —— 第三节课 nano-Gbrain 端到端真跑脚本（真连库 + 真 embedding + 真 LLM）
// 用固定名的隔离 source 做沙箱（跑前先清旧、幂等可重跑）；跑完【留下沙箱】供 Jupyter 里的 Python query_df 查看产物。
// 用法：
//   bun run scripts/l3-e2e-demo.ts               # capture→dream→search→ask，留沙箱
//   bun run scripts/l3-e2e-demo.ts --cleanup-only # 只清理沙箱，不跑
import { getNanoBrainPool, closeNanoBrainPool } from '../modules/nano-brain/src/db';
import { createPublicSource } from '../modules/nano-brain/src/core/sources';
import { putMarkdownPage } from '../modules/nano-brain/src/core/pages';
import { runDream } from '../modules/nano-brain/src/core/dream/runner';
import { searchNanoBrain } from '../modules/nano-brain/src/core/search';
import { askNanoBrain } from '../modules/nano-brain/src/core/ask';

// 管理员上下文（真跑需要 admin 才能建 public source）
const admin = { userId: 'l3-course-admin', username: 'l3-course-admin', isAdmin: true };
const SANDBOX_NAME = 'nano-course-l3'; // 固定名，Python 侧按此名查沙箱产物

// 按外键依赖顺序删掉某个 source 的全部数据（子表先于父表），否则 FK 约束会挡住删除
async function deleteSourceCascade(pool: any, sourceId: string): Promise<void> {
  await pool.query(`DELETE FROM dream_phase_runs WHERE run_id IN (SELECT id FROM dream_runs WHERE target_source_id = $1)`, [sourceId]);
  await pool.query(`DELETE FROM dream_runs WHERE target_source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM dream_locks WHERE target_source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM links WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM chunks WHERE source_id = $1`, [sourceId]);
  // 事实层：facts.source_id 与 fact_submissions.target_source_id 都是 ON DELETE RESTRICT，
  // 必须先显式删掉，否则最后删 sources 会被外键挡住（fact_conflicts 是 CASCADE，先删更稳）
  await pool.query(`DELETE FROM fact_conflicts WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM facts WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM fact_submissions WHERE target_source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM page_members WHERE theme_page_id IN (SELECT id FROM pages WHERE source_id = $1) OR member_page_id IN (SELECT id FROM pages WHERE source_id = $1)`, [sourceId]);
  await pool.query(`DELETE FROM page_versions WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM page_provenance WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM page_dream_state WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM raw_document_compile_state WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM raw_chunks WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM raw_documents WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM pages WHERE source_id = $1`, [sourceId]);
  await pool.query(`DELETE FROM sources WHERE id = $1`, [sourceId]);
}

// 清掉所有叫 SANDBOX_NAME 的旧沙箱（幂等：重跑不会撞已存在的 source）
async function cleanupSandbox(pool: any): Promise<number> {
  const prior = await pool.query(`SELECT id FROM sources WHERE name = $1`, [SANDBOX_NAME]);
  for (const r of prior.rows) await deleteSourceCascade(pool, r.id);
  return prior.rows.length;
}

async function main() {
  const pool = getNanoBrainPool();

  // --cleanup-only：只清沙箱、不跑（课件最后一步用它清理，不污染生产）
  if (process.argv.includes('--cleanup-only')) {
    const n = await cleanupSandbox(pool);
    console.log(`[cleanup] 已清理 ${n} 个名为 ${SANDBOX_NAME} 的沙箱 source`);
    await closeNanoBrainPool();
    return;
  }

  // ── 步骤三：capture —— 先清旧沙箱，再建隔离 source + 真实写入三页（触发真 embedding） ──
  await cleanupSandbox(pool); // 幂等：先清掉上次跑留下的同名沙箱
  const src = await createPublicSource(admin, { name: SANDBOX_NAME });
  // 页1「张三」：正文手写 [[李四]] → 落一条 manual 链（张三→李四页）
  await putMarkdownPage(admin, {
    sourceId: src.id, slug: 'zhang-san', title: '张三', contentType: 'text/markdown',
    body: `# 张三\n\n张三是技术负责人，向李四汇报，详见 [[李四]] 的介绍。`,
  });
  // 页2「李四」：被提及的目标页（slug 就等于标题「李四」，所以页1 写 [[李四]] 能直接连上）
  await putMarkdownPage(admin, {
    sourceId: src.id, slug: '李四', title: '李四', contentType: 'text/markdown',
    body: `# 李四\n\n李四是部门总监，2024 年主导了知识中台项目。`,
  });
  // 页3「王五」：正文字面提及「李四」但【不写 [[]]】——留给 dream 的 auto-link mentions 路自动织一条 auto 链
  await putMarkdownPage(admin, {
    sourceId: src.id, slug: 'wang-wu', title: '王五', contentType: 'text/markdown',
    body: `# 王五\n\n王五与李四同属技术团队，共同推进了 2024 年的知识中台项目。`,
  });
  const before = await pool.query(
    `SELECT (SELECT count(*) FROM pages WHERE source_id = $1) AS pages,
            (SELECT count(*) FROM chunks WHERE source_id = $1) AS chunks,
            (SELECT count(*) FROM links WHERE source_id = $1) AS links`, [src.id]);
  console.log('[capture 后] 真实产物计数：', before.rows[0]);

  // ── 步骤四：dream —— 真跑一次后台自治（抽链 / 刷 embedding / 自动互链 / 健康巡检） ──
  const report = await runDream(admin, {
    target: { type: 'public_source', sourceId: src.id },
    phases: ['extract_links', 'refresh_embeddings', 'auto_link', 'health_check'],
  });
  console.log('[dream 后] 相位执行结果：', report.phases?.map((p: any) => `${p.phase}:${p.status}`));
  const afterLinks = await pool.query(`SELECT origin, count(*) FROM links WHERE source_id = $1 GROUP BY origin`, [src.id]);
  console.log('[dream 后] 链按 origin 分布（应看到 auto 链被织出）：', afterLinks.rows);

  // ── 步骤五：search + ask —— 真检索 + 真 LLM 合成 ──
  const searchResult = await searchNanoBrain(admin, { query: '李四负责什么项目', source_id: src.id });
  console.log('[search] 召回候选数：', searchResult.results.length);
  const askResult = await askNanoBrain(admin, { query: '李四 2024 年主导了什么项目', source_id: src.id });
  console.log('[ask] LLM 是否被调用：', askResult.llmUsed, '｜答案：', askResult.answer);

  // 【不清理】——把沙箱留在库里，供 Jupyter 里的 Python query_df 查看产物；清理由 --cleanup-only 单独做
  console.log(`\n[done] 沙箱 source 已留库：name=${SANDBOX_NAME} id=${src.id}（用 query_df 查看产物；跑完用 --cleanup-only 清理）`);
  await closeNanoBrainPool();
}

main().catch((e) => { console.error(e); process.exit(1); });

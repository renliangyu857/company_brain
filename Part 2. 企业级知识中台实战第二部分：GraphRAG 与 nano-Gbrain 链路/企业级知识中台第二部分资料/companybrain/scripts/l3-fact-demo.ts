// scripts/l3-fact-demo.ts —— 补齐第四产物"事实"：提交一条事实候选 + 管理员审核通过（真连库）
// 用法：bun run scripts/l3-fact-demo.ts   # 往 nano-course-l3 沙箱里提交并审批一条事实
import { getNanoBrainPool, closeNanoBrainPool } from '../modules/nano-brain/src/db';
import { submitFactSubmission } from '../modules/nano-brain/src/core/fact-submissions';
import { reviewFactSubmission } from '../modules/nano-brain/src/core/fact-review';

// 管理员上下文：submit 谁都能提，但 review（审批）源码里硬校验 isAdmin，必须 admin
const admin = { userId: 'l3-course-admin', username: 'l3-course-admin', isAdmin: true };
const SANDBOX_NAME = 'nano-course-l3'; // 复用 capture 建的同名沙箱 source

async function main() {
  const pool = getNanoBrainPool();
  // 找到 capture 那步建好的沙箱 source（事实要挂在同一个 source 下，query_df 才查得到）
  const { rows } = await pool.query(`SELECT id FROM sources WHERE name = $1 LIMIT 1`, [SANDBOX_NAME]);
  if (rows.length === 0) {
    console.log(`[跳过] 没找到沙箱 ${SANDBOX_NAME}，请先跑 l3-e2e-demo.ts 建它`);
    await closeNanoBrainPool();
    return;
  }
  const sourceId = rows[0].id;

  // 第一步·提交事实候选：普通提交入口，写进 fact_submissions 表，状态 pending_review（待审）
  const submission = await submitFactSubmission(admin, {
    targetSourceId: sourceId,
    rawClaim: '李四在 2024 年主导了知识中台项目',   // 原始事实线索
    rawEvidenceText: '来自王五页与李四页的正文陈述', // 证据文本（可选）
  });
  console.log('[submit] 事实候选已提交，状态：', submission.status, '（应为 pending_review）');

  // 第二步·管理员审核通过：只有 action='approve' 才调 insertApprovedFact 真正写入 facts 表 + 向量化
  const result = await reviewFactSubmission(admin, {
    submissionId: submission.id,
    action: 'approve',                              // approve / reject / request_changes 三选一
    approvedFact: {                                 // approve 时必须给结构化的事实内容
      fact: '李四在 2024 年主导了知识中台项目',      // 事实断言正文（必填）
      kind: 'fact',                                 // 事实类型（fact/event/preference/commitment/belief）
      confidence: 0.9,                              // 置信度（必填）
      notability: 'high',                           // 重要度 high/medium/low（必填）
      // 注意：normalizeApprovedFact 从 snake_case 键读值（facts.ts:180），多词字段必须 snake_case
      entity_slug: '李四',                           // 关联实体（可选）
      claim_metric: '主导项目',                      // 结构化口径：指标（可选，供冲突检测归一）
      claim_period: '2024',                         // 结构化口径：期间（可选）
    },
  });
  // 审核结果：submission 状态转 approved，result.fact 是刚写进 facts 表的那条事实
  console.log('[review] 审核后 submission 状态：', result.submission.status, '｜写入 facts 的事实 id：', result.fact?.id);
  await closeNanoBrainPool();
}

main().catch((e) => { console.error(e); process.exit(1); });

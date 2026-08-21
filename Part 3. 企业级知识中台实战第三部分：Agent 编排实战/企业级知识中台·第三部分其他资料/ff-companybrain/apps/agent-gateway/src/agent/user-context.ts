import type { UserContext } from '@ff/contracts';
import type { StoreUser } from '@ff/platform/platform-store';
import { defaultOrgTeamFor } from '@ff/platform/org-team-defaults';

// P36b T1（gateway org/team resolver 硬前置）：把 gateway 运行时的 UserContext 桥接到
// platform 检索层需要的 StoreUser，补齐 organizationId/teamIds 默认值。
// 与 web `mapApiUser`（apps/web/lib/server/auth-store.ts）共用 `defaultOrgTeamFor`，同源不漂移。
// UserContext 若已带真实 organizationId/teamIds（真 identity 未来补上后），优先用真实值，
// 只在缺失时回落默认值——resolver 只补默认，不覆盖已知真值。
export function resolveStoreUser(user: UserContext): StoreUser {
  const defaults = defaultOrgTeamFor(user.isAdmin);
  return {
    userId: user.userId,
    name: user.username,
    role: user.isAdmin ? 'admin' : 'member',
    organizationId: user.organizationId ?? defaults.organizationId,
    teamIds: user.teamIds ?? defaults.teamIds,
  };
}

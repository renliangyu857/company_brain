"""Feature 001 · T8 · FR-114/115:AGE 迁移拆分响亮报错 + 不连坐(考卷 AM-115)。

无法在装了 AGE 的开发库里制造"缺 AGE",故用 mock 连接令 CREATE EXTENSION age 失败,
验证:① 核心 schema(vector + 非图表)照常建成 ② AGE 缺失响亮报错(error_code + 运维指引)
③ 迁移非整体崩(migrate_database 不 crash) ④ 图能力显式 unavailable。两极端都不发生。
"""

import unittest
from unittest import mock

import graph_rag.db.migrations as migrations


class _FakeCursor:
    def __init__(self, executed, fail_on_age):
        self.executed = executed
        self.fail_on_age = fail_on_age

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def execute(self, sql, params=None):
        self.executed.append(sql)
        if self.fail_on_age and "EXTENSION IF NOT EXISTS age" in sql:
            raise RuntimeError("could not open extension control file \"age.control\"")

    def fetchone(self):
        return None


class _FakeConn:
    def __init__(self, executed, fail_on_age):
        self.executed = executed
        self.fail_on_age = fail_on_age

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def cursor(self):
        return _FakeCursor(self.executed, self.fail_on_age)

    def commit(self):
        pass


class AgeMigrationSplitTest(unittest.TestCase):
    def test_am115_age_missing_loud_error_no_collateral(self):
        executed: list[str] = []
        with mock.patch.object(migrations, "get_connection", lambda: _FakeConn(executed, fail_on_age=True)):
            # ① AGE 缺失 → ensure_age_extension 响亮报错(error_code + 运维指引),非静默降级。
            with self.assertRaises(migrations.GraphAgeUnavailableError) as ctx:
                migrations.ensure_age_extension()
            self.assertEqual(ctx.exception.error_code, "age_unavailable")
            self.assertIn("运维指引", str(ctx.exception))
            self.assertIn("CREATE EXTENSION age", str(ctx.exception))

            # ② migrate_database:核心 schema 先建成(vector + 非图表),AGE 失败被捕获 → 不整体崩、不连坐。
            executed.clear()
            migrations.migrate_database()  # 非整模块死:不抛异常
            joined = "\n".join(executed)
            self.assertIn("CREATE EXTENSION IF NOT EXISTS vector", joined, "vector 扩展应照常建成")
            self.assertIn("graph_sources", joined, "非图表应照常建成")
            self.assertIn("graph_documents", joined, "非图表应照常建成")
            self.assertTrue(any("EXTENSION IF NOT EXISTS age" in s for s in executed), "AGE 应被独立尝试")

            # ④ 图能力显式 unavailable(pg_extension 查不到 age → False)。
            self.assertFalse(migrations.is_age_available())

    def test_age_available_when_present(self):
        # is_age_available True 分支:pg_extension 命中 age(fetchone 非空)。
        class _CursorWithAge(_FakeCursor):
            def fetchone(self):
                return (1,)

        class _ConnWithAge(_FakeConn):
            def cursor(self):
                return _CursorWithAge(self.executed, False)

        with mock.patch.object(migrations, "get_connection", lambda: _ConnWithAge([], False)):
            self.assertTrue(migrations.is_age_available())


if __name__ == "__main__":
    unittest.main()

"""I103：graph_stats() 不接 user，任意内部用户可见跨 workspace 全局实体样本。

修复方向：graph_stats(user) 非 admin 按可读 source(private-owned + public)的 workspace
过滤；admin 仍看全局。用真实 graph_rag_db 落两个独立 private source(不同 owner)各插一条
"0000_"前缀实体(保证字母序排第一，必进 sample_entities 前 24)，验证权限边界：
testerA 看不到 testerB 的私有实体名，admin 两者都看得到。
"""

import unittest
from uuid import uuid4

from graph_rag.core import graph_stats as graph_stats_module
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection


def _create_source(owner_user_id: str, kind: str = "private") -> tuple[str, str]:
    source_id = str(uuid4())
    workspace = f"pytest_stats_{uuid4().hex[:12]}"
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO graph_sources (id, name, kind, workspace, owner_user_id, created_by)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                (
                    source_id,
                    f"pytest-stats-source-{uuid4().hex[:8]}",
                    kind,
                    workspace,
                    owner_user_id if kind == "private" else None,
                    owner_user_id,
                ),
            )
        connection.commit()
    return source_id, workspace


def _entity_table(connection) -> str:
    row = connection.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_name LIKE 'lightrag_vdb_entity%' "
        "ORDER BY table_name LIMIT 1"
    ).fetchone()
    return row["table_name"]


def _insert_entity(workspace: str, entity_name: str) -> None:
    with get_connection() as connection:
        table = _entity_table(connection)
        connection.execute(
            f'INSERT INTO "{table}" (id, workspace, entity_name, content) VALUES (%s, %s, %s, %s)',
            (f"pytest-ent-{uuid4().hex[:12]}", workspace, entity_name, entity_name),
        )
        connection.commit()


def _delete_source(source_id: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM graph_sources WHERE id = %s", (source_id,))
        connection.commit()


class GraphStatsPermissionTest(unittest.TestCase):
    def setUp(self) -> None:
        self._source_ids: list[str] = []

    def tearDown(self) -> None:
        for source_id in self._source_ids:
            _delete_source(source_id)

    def _new_private_source(self, owner_user_id: str) -> str:
        source_id, workspace = _create_source(owner_user_id, kind="private")
        self._source_ids.append(source_id)
        return workspace

    def test_non_admin_cannot_see_other_users_private_entities(self):
        marker_a = f"0000_pytest_entity_a_{uuid4().hex[:8]}"
        marker_b = f"0000_pytest_entity_b_{uuid4().hex[:8]}"
        workspace_a = self._new_private_source("pytest-userA")
        workspace_b = self._new_private_source("pytest-userB")
        _insert_entity(workspace_a, marker_a)
        _insert_entity(workspace_b, marker_b)

        user_a = UserContext(user_id="pytest-userA", username="pytest-userA", is_admin=False)
        result = graph_stats_module.graph_stats(user_a)

        self.assertIn(marker_a, result["sample_entities"])
        self.assertNotIn(marker_b, result["sample_entities"])

    def test_admin_sees_all_workspaces(self):
        marker_a = f"0000_pytest_entity_admin_a_{uuid4().hex[:8]}"
        marker_b = f"0000_pytest_entity_admin_b_{uuid4().hex[:8]}"
        workspace_a = self._new_private_source("pytest-userC")
        workspace_b = self._new_private_source("pytest-userD")
        _insert_entity(workspace_a, marker_a)
        _insert_entity(workspace_b, marker_b)

        admin = UserContext(user_id="pytest-admin", username="pytest-admin", is_admin=True)
        result = graph_stats_module.graph_stats(admin)

        self.assertIn(marker_a, result["sample_entities"])
        self.assertIn(marker_b, result["sample_entities"])

    def test_scoped_sources_count_excludes_others_private_sources(self):
        self._new_private_source("pytest-userE")
        source_id_f, _workspace_f = _create_source("pytest-userF", kind="private")
        self._source_ids.append(source_id_f)

        admin = UserContext(user_id="pytest-admin", username="pytest-admin", is_admin=True)
        user_e = UserContext(user_id="pytest-userE", username="pytest-userE", is_admin=False)

        admin_result = graph_stats_module.graph_stats(admin)
        scoped_result = graph_stats_module.graph_stats(user_e)

        self.assertGreaterEqual(admin_result["sources"], scoped_result["sources"] + 1)
        self.assertGreaterEqual(scoped_result["sources"], 1)


if __name__ == "__main__":
    unittest.main()

"""#5：graph source 级删除 —— 清 AGE 图 + LightRAG 内部表 + graph_documents + graph_sources。

用真实 graph_rag_db：手工建一个真实 AGE 图(create_graph)+ 往几张 lightrag_* 固定表
和一张 vdb_* 前缀表插行(workspace 标记)+ 插一条 graph_documents，验证删除后：
AGE 图消失、各表该 workspace 行清零、graph_documents/graph_sources 清零，且不动
另一个 source 的 workspace 数据(隔离红线)。
"""

import asyncio
import contextlib
import unittest
from uuid import uuid4

from graph_rag.core import documents, source_deletion
from graph_rag.core.errors import GraphRagError, GraphRagPermissionError
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection


def _create_source(owner_user_id: str) -> tuple[str, str]:
    source_id = str(uuid4())
    workspace = f"pytest_del_{uuid4().hex[:12]}"
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO graph_sources (id, name, kind, workspace, owner_user_id, created_by)
                VALUES (%s, %s, 'private', %s, %s, %s)
                """,
                (source_id, f"pytest-del-source-{uuid4().hex[:8]}", workspace, owner_user_id, owner_user_id),
            )
        connection.commit()
    return source_id, workspace


def _create_age_graph(graph_name: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("LOAD 'age'")
            cursor.execute('SET search_path = ag_catalog, "$user", public')
            cursor.execute("SELECT create_graph(%s)", (graph_name,))
        connection.commit()


def _age_graph_exists(graph_name: str) -> bool:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("LOAD 'age'")
            cursor.execute('SET search_path = ag_catalog, "$user", public')
            cursor.execute("SELECT 1 FROM ag_graph WHERE name = %s", (graph_name,))
            return cursor.fetchone() is not None


def _insert_lightrag_rows(workspace: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO lightrag_doc_status (workspace, id, content_summary, content_length, status)
                VALUES (%s, %s, 'pytest summary', 10, 'processed')
                """,
                (workspace, f"pytest-doc-{uuid4().hex[:8]}"),
            )
            cursor.execute(
                "SELECT table_name FROM information_schema.tables "
                "WHERE table_schema='public' AND table_name LIKE 'lightrag_vdb_entity%' LIMIT 1"
            )
            entity_table = cursor.fetchone()["table_name"]
            cursor.execute(
                f'INSERT INTO "{entity_table}" (id, workspace, entity_name, content) VALUES (%s, %s, %s, %s)',
                (f"pytest-ent-{uuid4().hex[:8]}", workspace, "pytest-entity", "pytest-entity"),
            )
        connection.commit()


def _count_workspace_rows(table: str, workspace: str) -> int:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(f'SELECT count(*) AS c FROM "{table}" WHERE workspace = %s', (workspace,))
            return cursor.fetchone()["c"]


def _insert_document(source_id: str) -> str:
    document_id = str(uuid4())
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO graph_documents (id, source_id, original_filename, file_type, status, content_text, metadata, uploaded_by)
                VALUES (%s, %s, 'doc.txt', 'txt', 'ready', 'hello', '{}'::jsonb, %s)
                """,
                (document_id, source_id, "tester"),
            )
        connection.commit()
    return document_id


def _source_exists(source_id: str) -> bool:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM graph_sources WHERE id = %s", (source_id,))
            return cursor.fetchone() is not None


def _cleanup_source(source_id: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("DELETE FROM graph_sources WHERE id = %s", (source_id,))
        connection.commit()


class DeleteSourceCascadeTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self._pending_cleanup: list[str] = []

    def tearDown(self) -> None:
        for source_id in self._pending_cleanup:
            _cleanup_source(source_id)

    async def test_deletes_age_graph_and_lightrag_rows_and_source(self):
        source_id, workspace = _create_source("pytest-owner-a")
        self._pending_cleanup.append(source_id)
        graph_name = f"{workspace}_chunk_entity_relation"
        _create_age_graph(graph_name)
        _insert_lightrag_rows(workspace)
        _insert_document(source_id)

        self.assertTrue(_age_graph_exists(graph_name))
        self.assertEqual(_count_workspace_rows("lightrag_doc_status", workspace), 1)

        admin = UserContext(user_id="pytest-admin", username="pytest-admin", is_admin=True)
        await source_deletion.delete_source_cascade(admin, source_id)

        self.assertFalse(_age_graph_exists(graph_name))
        self.assertEqual(_count_workspace_rows("lightrag_doc_status", workspace), 0)
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT count(*) AS c FROM graph_documents WHERE source_id = %s", (source_id,))
                self.assertEqual(cursor.fetchone()["c"], 0)
        self.assertFalse(_source_exists(source_id))

    async def test_does_not_touch_other_sources_workspace(self):
        target_id, target_ws = _create_source("pytest-owner-b")
        other_id, other_ws = _create_source("pytest-owner-c")
        self._pending_cleanup.extend([target_id, other_id])
        _insert_lightrag_rows(target_ws)
        _insert_lightrag_rows(other_ws)

        admin = UserContext(user_id="pytest-admin", username="pytest-admin", is_admin=True)
        await source_deletion.delete_source_cascade(admin, target_id)

        self.assertEqual(_count_workspace_rows("lightrag_doc_status", target_ws), 0)
        self.assertEqual(_count_workspace_rows("lightrag_doc_status", other_ws), 1)
        self.assertTrue(_source_exists(other_id))

    async def test_idempotent_when_graph_never_existed(self):
        """graph 从未建过(比如从没成功 ingest 过就删)也不该报错。"""
        source_id, workspace = _create_source("pytest-owner-d")
        self._pending_cleanup.append(source_id)

        admin = UserContext(user_id="pytest-admin", username="pytest-admin", is_admin=True)
        await source_deletion.delete_source_cascade(admin, source_id)

        self.assertFalse(_source_exists(source_id))

    async def test_rejects_non_owner_non_admin(self):
        source_id, workspace = _create_source("pytest-owner-e")
        self._pending_cleanup.append(source_id)

        stranger = UserContext(user_id="pytest-stranger", username="pytest-stranger", is_admin=False)
        with self.assertRaises(GraphRagPermissionError):
            await source_deletion.delete_source_cascade(stranger, source_id)

        self.assertTrue(_source_exists(source_id))

    async def test_raises_not_found_for_missing_source(self):
        admin = UserContext(user_id="pytest-admin", username="pytest-admin", is_admin=True)
        with self.assertRaises(GraphRagError):
            await source_deletion.delete_source_cascade(admin, str(uuid4()))


class _StubCursor:
    """隔离测试用：不连真库，只模拟 to_regclass 存在性检查的返回。"""

    def __init__(self, existing_tables: set[str]) -> None:
        self._existing = existing_tables
        self._last_result: dict | None = None

    def execute(self, sql, params=None) -> None:
        assert "to_regclass" in sql, f"unexpected SQL in stub: {sql}"
        table_ref = params[0]
        table_name = table_ref.split(".", 1)[1]
        self._last_result = {"exists": table_name in self._existing}

    def fetchone(self):
        return self._last_result


class ExistingTablesFilterTest(unittest.TestCase):
    """Codex 必修1：固定表在全新库(从未 ingest 过任何 source)里不存在时，
    delete_source_cascade 不该对它们无条件 DELETE(会因 relation does not exist 整
    事务失败)。用 stub cursor 隔离验证 _existing_tables 会把不存在的表过滤掉——
    共享 dev DB 里这些表已被其它测试/真实 ingest 创建过，没法通过真删表来复现
    "全新库"场景，因此在这一层做隔离单测。"""

    def test_filters_out_nonexistent_fixed_tables(self):
        cursor = _StubCursor(existing_tables={"lightrag_doc_chunks", "lightrag_doc_status"})
        result = source_deletion._existing_tables(cursor, source_deletion._LIGHTRAG_FIXED_TABLES)
        self.assertEqual(set(result), {"lightrag_doc_chunks", "lightrag_doc_status"})

    def test_returns_empty_list_when_no_fixed_tables_exist(self):
        """对应真实场景：全新库一张 lightrag_* 表都没有，也不该报错。"""
        cursor = _StubCursor(existing_tables=set())
        result = source_deletion._existing_tables(cursor, source_deletion._LIGHTRAG_FIXED_TABLES)
        self.assertEqual(result, [])


class DeleteSourceIngestBarrierTest(unittest.IsolatedAsyncioTestCase):
    """Codex 必修2：source 删除前必须等在途 ingest task 跑完，否则 in-flight 写入
    会在删除事务之后继续往(已清空的)workspace 写，留下孤儿数据。"""

    def setUp(self) -> None:
        self._pending_cleanup: list[str] = []

    def tearDown(self) -> None:
        for source_id in self._pending_cleanup:
            _cleanup_source(source_id)

    async def test_rejects_deletion_with_conflict_when_ingest_still_in_flight(self):
        source_id, workspace = _create_source("pytest-owner-barrier-a")
        self._pending_cleanup.append(source_id)
        _insert_lightrag_rows(workspace)

        async def _slow_ingest():
            await asyncio.sleep(5)

        task = asyncio.create_task(_slow_ingest())
        documents._track_ingest_task(workspace, task)
        try:
            admin = UserContext(user_id="pytest-admin", username="pytest-admin", is_admin=True)
            with self.assertRaises(GraphRagError) as ctx:
                await source_deletion.delete_source_cascade(admin, source_id, wait_seconds=0.05)
            self.assertEqual(ctx.exception.code, "conflict")

            # 拒绝删除意味着一行都不能少：没有产生"删了一半"的孤儿状态。
            self.assertTrue(_source_exists(source_id))
            self.assertEqual(_count_workspace_rows("lightrag_doc_status", workspace), 1)
        finally:
            task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await task
            documents._untrack_ingest_task(workspace, task)

    async def test_proceeds_once_in_flight_ingest_completes_within_wait_budget(self):
        source_id, workspace = _create_source("pytest-owner-barrier-b")
        self._pending_cleanup.append(source_id)
        _insert_lightrag_rows(workspace)

        async def _quick_ingest():
            await asyncio.sleep(0.05)

        task = asyncio.create_task(_quick_ingest())
        documents._track_ingest_task(workspace, task)

        admin = UserContext(user_id="pytest-admin", username="pytest-admin", is_admin=True)
        await source_deletion.delete_source_cascade(admin, source_id, wait_seconds=2.0)

        self.assertFalse(_source_exists(source_id))
        self.assertEqual(_count_workspace_rows("lightrag_doc_status", workspace), 0)

    async def test_no_in_flight_tasks_deletes_immediately(self):
        """回归：绝大多数场景下这个 workspace 根本没有在途 task，屏障不能拖慢正常删除。"""
        source_id, workspace = _create_source("pytest-owner-barrier-c")
        self._pending_cleanup.append(source_id)

        admin = UserContext(user_id="pytest-admin", username="pytest-admin", is_admin=True)
        await source_deletion.delete_source_cascade(admin, source_id, wait_seconds=0.01)

        self.assertFalse(_source_exists(source_id))


if __name__ == "__main__":
    unittest.main()

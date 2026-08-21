"""#5：graph source 级联硬删除 —— 补齐 graph-rag 一直缺失的 source 级删除能力。

删 source 之前，删文档(archive_document)只软删 graph_documents 行 + 调用
LightRAG 按 doc id 删，从不清 AGE 图和 lightrag_* 内部表；source 被删后，AGE 里
留下孤儿空图、lightrag_* 表留下孤儿 workspace 行。这里做的是"删 source 本身"这一步，
按 workspace 精确清理，不影响其它 source。

只有 admin 或 source owner 可以调用(assert_can_manage_source 把关，与其它
source 管理操作同一权限模型)。幂等：AGE 图不存在、lightrag_* 表该 workspace 无行
都不报错。单事务：一次连接内顺序执行完 AGE drop + 各表 DELETE + graph_documents/
graph_sources DELETE 再统一 commit，避免中途失败留一半。
"""

from __future__ import annotations

import asyncio
import re

from graph_rag.config import get_settings
from graph_rag.core.documents import wait_for_workspace_ingest_tasks
from graph_rag.core.errors import GraphRagError
from graph_rag.core.lightrag_service import forget_lightrag_instance
from graph_rag.core.sources import assert_can_manage_source, get_source_by_id
from graph_rag.core.types import UserContext
from graph_rag.db import get_connection

# 固定命名的 lightrag_* 表(与 embedding 维度无关)。
_LIGHTRAG_FIXED_TABLES = (
    "lightrag_doc_chunks",
    "lightrag_doc_full",
    "lightrag_doc_status",
    "lightrag_full_entities",
    "lightrag_full_relations",
    "lightrag_llm_cache",
    "lightrag_entity_chunks",
    "lightrag_relation_chunks",
)

# 按 embedding 模型/维度带后缀的 vdb 表(如 _qwen_qwen3_embedding_8b_1024d)，
# 动态发现而非硬编码维度——同一 workspace 历史上可能用过不同维度的模型。
_LIGHTRAG_VDB_TABLE_PREFIXES = (
    "lightrag_vdb_chunks_",
    "lightrag_vdb_entity_",
    "lightrag_vdb_relation_",
)


def _age_graph_name(workspace: str) -> str:
    safe_workspace = re.sub(r"[^a-zA-Z0-9_]", "_", workspace)
    return f"{safe_workspace}_chunk_entity_relation"


def _find_vdb_tables(cursor, prefix: str) -> list[str]:
    cursor.execute(
        "SELECT table_name FROM information_schema.tables "
        "WHERE table_schema = 'public' AND table_name LIKE %s",
        (prefix + "%",),
    )
    return [row["table_name"] for row in cursor.fetchall()]


def _existing_tables(cursor, candidates: tuple[str, ...]) -> list[str]:
    """Codex 必修：固定命名表在从未 ingest 过任何 source 的全新库里根本不存在
    （db/migrations.py 只建 graph_sources/graph_documents，lightrag_* 由 LightRAG
    首次 init 才建）。之前对固定表无条件 DELETE，在这种库上会因
    "relation does not exist" 整事务失败，删不掉一个空 source。这里和 vdb 动态表
    同样先查存在再删，保持行为一致。"""
    existing: list[str] = []
    for table in candidates:
        cursor.execute("SELECT to_regclass(%s) IS NOT NULL AS exists", (f"public.{table}",))
        if cursor.fetchone()["exists"]:
            existing.append(table)
    return existing


async def delete_source_cascade(user: UserContext, source_id: str, *, wait_seconds: float | None = None) -> None:
    source = await get_source_by_id(source_id)
    if not source:
        raise GraphRagError("source 不存在", "not_found")
    assert_can_manage_source(user, source)

    workspace = source.workspace

    # Codex 必修：#5 的删除和 I105 的后台 ingest task 是同一批数据的两个写者。
    # 若此刻还有在途 ingest 在往这个 workspace 写，删完 AGE 图/lightrag_* 表后它
    # 可能继续写，留下孤儿数据——正是本函数要消灭的东西。等在途 task 跑完再删；
    # 超时不 cancel（cancel 不保证真停止，是 I105 之前的病根），直接拒绝本次删除。
    wait_budget = get_settings().delete_wait_seconds if wait_seconds is None else wait_seconds
    if not await wait_for_workspace_ingest_tasks(workspace, wait_budget):
        raise GraphRagError("该 source 仍有文档正在写入，请稍后重试删除", "conflict")

    graph_name = _age_graph_name(workspace)

    await asyncio.to_thread(_delete_cascade_sync, workspace, source_id, graph_name)

    forget_lightrag_instance(workspace)


def _delete_cascade_sync(workspace: str, source_id: str, graph_name: str) -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("LOAD 'age'")
            cursor.execute('SET search_path = ag_catalog, "$user", public')
            cursor.execute("SELECT 1 FROM ag_graph WHERE name = %s", (graph_name,))
            if cursor.fetchone() is not None:
                cursor.execute("SELECT drop_graph(%s, true)", (graph_name,))

            for table in _existing_tables(cursor, _LIGHTRAG_FIXED_TABLES):
                cursor.execute(f'DELETE FROM "{table}" WHERE workspace = %s', (workspace,))
            for prefix in _LIGHTRAG_VDB_TABLE_PREFIXES:
                for table in _find_vdb_tables(cursor, prefix):
                    cursor.execute(f'DELETE FROM "{table}" WHERE workspace = %s', (workspace,))

            # UB-2 必修：上面为 AGE drop_graph 设了 search_path = ag_catalog,...，而 AGE 在
            # ag_catalog schema 下自带同名空影子表 graph_sources/graph_documents。若这两条
            # DELETE 不 schema 限定，会解析到 ag_catalog 的空表、删 0 行，真正的 public 行成
            # 孤儿。这里显式 public. 限定，确保删的是 registry 真表。
            cursor.execute("DELETE FROM public.graph_documents WHERE source_id = %s", (source_id,))
            cursor.execute("DELETE FROM public.graph_sources WHERE id = %s", (source_id,))

            # UB-2 必修：连接来自池化复用（db.get_connection），commit 后 search_path 这类
            # 会话级设置不会被归还时的 rollback 撤销，会泄漏到下一个借用者——导致后续
            # get_source_by_id 等未 schema 限定的 SELECT 也命中 ag_catalog 空影子表返回 404。
            # 归还前复位 search_path，避免污染同连接的后续查询。
            cursor.execute('SET search_path = "$user", public')
        connection.commit()

import asyncio
import logging

from graph_rag.config import get_settings
from graph_rag.core.documents import get_readable_document
from graph_rag.core.lightrag_service import query_source
from graph_rag.core.sources import get_readable_source, list_readable_sources
from graph_rag.core.types import UserContext

logger = logging.getLogger("graph_rag")

SUPPORTED_QUERY_MODES = {"local", "global", "hybrid", "naive", "mix"}


def normalize_query(query: str) -> str:
    normalized = query.strip()
    if not normalized:
        raise ValueError("query 不能为空")
    if len(normalized) > 2000:
        raise ValueError("query 长度不能超过 2000 字符")
    return normalized


def has_evidence_context(context: object) -> bool:
    if context is None:
        return False
    text = str(context).strip()
    if not text:
        return False
    lowered = text.lower()
    return "[no-context]" not in lowered and "no context" not in lowered


async def search(
    user: UserContext,
    query: str,
    limit: int = 10,
    *,
    source_id: str | None = None,
    mode: str = "mix",
) -> dict:
    normalized_query = normalize_query(query)
    normalized_limit = max(1, min(int(limit), 30))
    normalized_mode = mode if mode in SUPPORTED_QUERY_MODES else "mix"
    settings = get_settings()
    sources = [await get_readable_source(user, source_id)] if source_id else await list_readable_sources(user)
    sources = sources[: settings.query_max_sources]  # C-A2：全域 fan-out 硬上限

    sem = asyncio.Semaphore(settings.query_concurrency)
    degraded: list[str] = []

    async def _query_one(source):
        # C-A2：单 source wait_for 超时守卫 + 失败降级（fail-open），一个坏 source 不拖垮整个全域问答。
        async with sem:
            try:
                context = await asyncio.wait_for(
                    query_source(source, normalized_query, mode=normalized_mode, limit=normalized_limit),
                    timeout=settings.query_timeout_seconds,
                )
            except asyncio.TimeoutError:
                logger.warning("graph query timeout: source=%s", source.id)
                degraded.append(source.id)
                return None
            except Exception:
                logger.exception("graph query failed: source=%s", source.id)
                degraded.append(source.id)
                return None
            if has_evidence_context(context):
                return {
                    "source_id": source.id,
                    "source_name": source.name,
                    "source_kind": source.kind,
                    "workspace": source.workspace,
                    "mode": normalized_mode,
                    "context": context,
                }
            return None

    # 异源审(deepseek)三验后定案：gather 故意不用 return_exceptions=True。_query_one 已 except Exception
    # 兜住 source 级失败(fail-open 记 degraded)；唯一能逃逸的 BaseException=CancelledError 只在整个 search 被
    # 外部取消时出现，此时传播取消、取消其它 source 正是正确语义。return_exceptions=True 反会吞掉取消。
    gathered = await asyncio.gather(*[_query_one(source) for source in sources])
    results = [item for item in gathered if item is not None][:normalized_limit]
    return {
        "query": normalized_query,
        "results": results,
        "limit": normalized_limit,
        "mode": normalized_mode,
        "degraded_sources": degraded,
    }


async def ask(
    user: UserContext,
    query: str,
    limit: int = 10,
    *,
    source_id: str | None = None,
    mode: str = "mix",
) -> dict:
    result = await search(user, query, limit, source_id=source_id, mode=mode)
    return {
        "query": result["query"],
        "answer": "",
        "citations": result["results"],
        "degraded_sources": result.get("degraded_sources", []),
        "note": "GraphRAG MCP/HTTP 返回检索依据；最终回答由 Agent 基于依据生成。",
    }


async def get_document_context(user: UserContext, document_id: str) -> dict:
    document = await get_readable_document(user, document_id)
    return {
        "id": document.id,
        "source_id": document.source_id,
        "original_filename": document.original_filename,
        "file_type": document.file_type,
        "status": document.status,
        "metadata": document.metadata,
        "content_text": document.content_text,
        "created_at": document.created_at.isoformat(),
        "updated_at": document.updated_at.isoformat(),
    }

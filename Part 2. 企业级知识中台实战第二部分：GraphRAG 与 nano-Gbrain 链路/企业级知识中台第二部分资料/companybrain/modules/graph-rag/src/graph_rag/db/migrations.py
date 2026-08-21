import sys

from graph_rag.db import get_connection


class GraphAgeUnavailableError(RuntimeError):
    """001 FR-114/115:AGE 扩展不可用。图能力不可用,但核心 schema(vector + 非图表)已建成、不连坐。"""

    error_code = "age_unavailable"


def migrate_database() -> None:
    # 001 FR-114/115:AGE 从主迁移事务拆出——先建核心 schema(vector + 非图表,独立提交),再独立步骤建 AGE。
    # AGE 缺失只让图能力不可用(响亮报错 + 运维指引),不回滚/不连坐核心 schema,不 crash 模块。
    _migrate_core_schema()
    try:
        ensure_age_extension()
    except GraphAgeUnavailableError as error:
        print(f"[graph-rag migrate] {error}", file=sys.stderr)  # 响亮日志;图能力置 unavailable,不中断启动。


def ensure_age_extension() -> None:
    """独立步骤/预检建 AGE 扩展。缺失/失败 → 抛 GraphAgeUnavailableError(error_code + 运维指引)。"""
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("CREATE EXTENSION IF NOT EXISTS age;")
            connection.commit()
    except GraphAgeUnavailableError:
        raise
    except Exception as error:
        raise GraphAgeUnavailableError(
            "AGE 扩展不可用（CREATE EXTENSION age 失败）：GraphRAG 图能力将不可用；"
            "核心 schema（vector 扩展 + 非图表）已建成、不受影响。"
            "运维指引：安装 Apache AGE 扩展（参见 apache/age 文档），在数据库执行 CREATE EXTENSION age 后重跑迁移；"
            f"原始错误：{error}"
        ) from error


def is_age_available() -> bool:
    """图能力可用性(供模块状态面 AdminIntegrationSettings.modules[].status 显示 unavailable)。"""
    try:
        with get_connection() as connection:
            with connection.cursor() as cursor:
                cursor.execute("SELECT 1 FROM pg_extension WHERE extname = 'age';")
                return cursor.fetchone() is not None
    except Exception:
        return False


def _migrate_core_schema() -> None:
    with get_connection() as connection:
        with connection.cursor() as cursor:
            cursor.execute("CREATE EXTENSION IF NOT EXISTS vector;")
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS graph_sources (
                  id TEXT PRIMARY KEY,
                  name TEXT NOT NULL,
                  description TEXT NOT NULL DEFAULT '',
                  kind TEXT NOT NULL CHECK (kind IN ('private', 'public')),
                  workspace TEXT NOT NULL UNIQUE,
                  owner_user_id TEXT,
                  created_by TEXT NOT NULL,
                  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                  archived_at TIMESTAMPTZ,
                  CHECK (
                    (kind = 'private' AND owner_user_id IS NOT NULL)
                    OR
                    (kind = 'public' AND owner_user_id IS NULL)
                  )
                );
                """
            )
            cursor.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_graph_sources_private_owner_name
                ON graph_sources (owner_user_id, name)
                WHERE kind = 'private' AND archived_at IS NULL;
                """
            )
            cursor.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_graph_sources_public_name
                ON graph_sources (name)
                WHERE kind = 'public' AND archived_at IS NULL;
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_graph_sources_readable
                ON graph_sources (kind, owner_user_id, archived_at);
                """
            )
            # 012 FR-320/322(发现待回报①):graph_sources 现无 metadata 列 → 加 jsonb metadata 存
            # per-source schema_profile_id(领域 schema 模板绑定)。幂等 ADD COLUMN IF NOT EXISTS,
            # 与 graph_documents.metadata 同型;既有行落回 '{}'(未绑 profile → 出厂默认,零回归)。
            cursor.execute(
                "ALTER TABLE graph_sources "
                "ADD COLUMN IF NOT EXISTS metadata JSONB NOT NULL DEFAULT '{}'::jsonb;"
            )
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS graph_documents (
                  id TEXT PRIMARY KEY,
                  source_id TEXT NOT NULL REFERENCES graph_sources(id) ON DELETE CASCADE,
                  original_filename TEXT NOT NULL,
                  file_type TEXT NOT NULL CHECK (file_type IN ('markdown', 'txt', 'text')),
                  status TEXT NOT NULL DEFAULT 'processing' CHECK (status IN ('processing', 'ready', 'failed', 'archived', 'quarantined')),
                  content_hash TEXT,
                  content_text TEXT NOT NULL,
                  metadata JSONB NOT NULL DEFAULT '{}'::jsonb,
                  uploaded_by TEXT NOT NULL,
                  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                  updated_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                  archived_at TIMESTAMPTZ
                );
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_graph_documents_source_status
                ON graph_documents (source_id, status, created_at DESC);
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_graph_documents_uploaded_by
                ON graph_documents (uploaded_by, created_at DESC);
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_graph_documents_metadata_gin
                ON graph_documents USING GIN (metadata);
                """
            )
            # 001 FR-112:已建库补 quarantined 隔离态到 status 约束(幂等 drop+add)。
            cursor.execute(
                "ALTER TABLE graph_documents DROP CONSTRAINT IF EXISTS graph_documents_status_check;"
            )
            cursor.execute(
                """
                ALTER TABLE graph_documents
                ADD CONSTRAINT graph_documents_status_check
                CHECK (status IN ('processing', 'ready', 'failed', 'archived', 'quarantined'));
                """
            )
            # 012 FR-326(发现待回报①):CSV/XLSX 结构化入图 → file_type CHECK 约束扩 'csv'/'xlsx'
            # (幂等 drop+add,参照上面 status 的 001 模式)。既有 'markdown'/'txt'/'text' 保留,零回归。
            cursor.execute(
                "ALTER TABLE graph_documents DROP CONSTRAINT IF EXISTS graph_documents_file_type_check;"
            )
            cursor.execute(
                """
                ALTER TABLE graph_documents
                ADD CONSTRAINT graph_documents_file_type_check
                CHECK (file_type IN ('markdown', 'txt', 'text', 'csv', 'xlsx'));
                """
            )
            # 013 T6(FR-421 / AM-1321):抽取复核待审队列。LLM 抽取的新实体/关系在复核开启的
            # source 上进 pending_review 态**而非直接入图**——存 review 队列(不入 LightRAG 图),
            # 故 pending 天然不被检索命中(检索读图存储,pending 不在图里)=状态即证据,
            # **无需改 011 检索侧 filter**(最小侵入,零 011 回归)。approved 才真入图,rejected 永不入图。
            # 状态机 pending_review → {approved | rejected};ON DELETE CASCADE 随 source 清理。
            cursor.execute(
                """
                CREATE TABLE IF NOT EXISTS graph_extraction_review (
                  id TEXT PRIMARY KEY,
                  source_id TEXT NOT NULL REFERENCES graph_sources(id) ON DELETE CASCADE,
                  kind TEXT NOT NULL CHECK (kind IN ('entity', 'relation')),
                  payload JSONB NOT NULL DEFAULT '{}'::jsonb,
                  status TEXT NOT NULL DEFAULT 'pending_review'
                    CHECK (status IN ('pending_review', 'approved', 'rejected')),
                  audit JSONB NOT NULL DEFAULT '[]'::jsonb,
                  created_at TIMESTAMPTZ NOT NULL DEFAULT now(),
                  updated_at TIMESTAMPTZ NOT NULL DEFAULT now()
                );
                """
            )
            cursor.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_graph_extraction_review_source_status
                ON graph_extraction_review (source_id, status, created_at);
                """
            )
        connection.commit()


def main() -> None:
    migrate_database()


if __name__ == "__main__":
    main()

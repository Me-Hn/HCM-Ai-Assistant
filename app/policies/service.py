"""Policy upload, activation, retrieval, and search rules."""

from datetime import datetime
import logging
from typing import Any, TypedDict
from uuid import UUID, uuid4

import psycopg
from psycopg.rows import dict_row

from app.audit import log_event
from app.auth import Action, Identity, can, same_company
from app.config import get_settings
from app.policies.documents import (
    PDF_TYPE,
    SECTION_HEADING,
    PolicyDocumentError,
    PolicyFileTooLarge,
    PolicyFileTypeUnsupported,
    PolicyUpload,
    extract_pages,
    split_pages,
    validate_upload,
)
from app.policies.embeddings import (
    Embedder,
    embed_texts,
    ensure_embedding_column_size,
)
from app.policies.storage import read_policy_file, save_policy_file
from app.policies.query import rewrite_queries, search_terms
from app.policies.catalog import policy_code
from app.policies.rerank import rerank
from app.policies.bm25 import fuse_candidates


logger = logging.getLogger(__name__)


class PolicyError(RuntimeError):
    pass


class PolicyPermissionDenied(PolicyError):
    pass


class PolicyNotFound(PolicyError):
    pass


class PolicyInputError(PolicyError):
    pass


class PolicyFileTooLargeError(PolicyInputError):
    pass


class PolicyFileTypeError(PolicyInputError):
    pass


class PolicyRecord(TypedDict):
    id: str
    name: str
    company_id: str
    version: int
    status: str
    file_id: str
    uploaded_by: str


class PolicySearchResult(TypedDict):
    text: str
    policy_id: str
    policy_name: str
    version: int
    page_number: int
    similarity: float
    policy_code: str | None
    chunk_id: int
    rerank_score: float


class PolicyListItem(TypedDict):
    id: str
    name: str
    version: int
    status: str
    uploaded_by: str
    created_at: datetime


class ActivePdfPolicy(TypedDict):
    policy_id: str
    policy_name: str
    version: int
    file_name: str
    section_count: int


async def upload_policy(
    user: Identity,
    company_id: str,
    name: str,
    file: PolicyUpload,
    *,
    embedder: Embedder | None = None,
    request_id: UUID | None = None,
) -> PolicyRecord:
    """Extract, embed, and save one draft policy version."""

    if not can(user, Action.MANAGE_POLICIES):
        raise PolicyPermissionDenied("You cannot upload policies")
    clean_company_id = company_id.strip()
    if not clean_company_id or not name.strip():
        raise PolicyInputError("Company ID and policy name are required")
    if not same_company(user, clean_company_id):
        raise PolicyPermissionDenied("Policies can be uploaded only for your company")

    settings = get_settings()
    try:
        validate_upload(file, settings.policy_max_file_bytes)
        chunks = split_pages(
            extract_pages(file), policy_name=name.strip(),
            policy_code=policy_code(file.file_name, name),
        )
    except PolicyFileTooLarge as error:
        raise PolicyFileTooLargeError(str(error)) from error
    except PolicyFileTypeUnsupported as error:
        raise PolicyFileTypeError(str(error)) from error
    except PolicyDocumentError as error:
        raise PolicyInputError(str(error)) from error
    if not chunks:
        raise PolicyInputError("Policy file contains no readable text")

    await ensure_embedding_column_size()
    vectors = await embed_texts(
        [text for _, text in chunks],
        input_type="document",
        embedder=embedder,
    )
    policy_id = uuid4()
    clean_name = name.strip()

    async with await psycopg.AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    ) as connection:
        await connection.execute(
            "SELECT pg_advisory_xact_lock(hashtext(%s))",
            (f"{clean_company_id}:{clean_name.lower()}",),
        )
        version_record = await connection.execute(
            """
            SELECT COALESCE(MAX(version), 0) + 1 AS version
            FROM policies
            WHERE company_id = %s AND LOWER(name) = LOWER(%s)
            """,
            (clean_company_id, clean_name),
        )
        version = (await version_record.fetchone())["version"]
        file_id = await save_policy_file(
            file.file_name.strip(),
            file.content_type,
            file.content,
            connection=connection,
        )
        record_cursor = await connection.execute(
            """
            INSERT INTO policies (
                id, name, company_id, version, status, file_id, uploaded_by
            )
            VALUES (%s, %s, %s, %s, 'draft', %s, %s)
            RETURNING
                id::text,
                name,
                company_id,
                version,
                status,
                file_id::text,
                uploaded_by
            """,
            (
                policy_id,
                clean_name,
                clean_company_id,
                version,
                file_id,
                user.user_id,
            ),
        )
        policy = await record_cursor.fetchone()
        async with connection.cursor() as cursor:
            await cursor.executemany(
                """
                INSERT INTO policy_chunks (
                    policy_id, page_number, chunk_text, embedding
                )
                VALUES (%s, %s, %s, %s::vector)
                """,
                [
                    (
                        policy_id,
                        page_number,
                        text,
                        _vector_literal(vector),
                    )
                    for (page_number, text), vector in zip(
                        chunks,
                        vectors,
                        strict=True,
                    )
                ],
            )

    await _audit_policy(user, "upload_policy", policy, request_id)
    return policy


async def activate_policy(
    user: Identity,
    policy_id: str,
    *,
    request_id: UUID | None = None,
) -> PolicyRecord:
    """Activate one version and archive its older active version."""

    if not can(user, Action.MANAGE_POLICIES):
        raise PolicyPermissionDenied("You cannot activate policies")

    settings = get_settings()
    async with await psycopg.AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT
                id::text,
                name,
                company_id,
                version,
                status,
                file_id::text,
                uploaded_by
            FROM policies
            WHERE id = %s
            FOR UPDATE
            """,
            (policy_id,),
        )
        policy = await cursor.fetchone()
        if policy is None or not same_company(user, policy["company_id"]):
            raise PolicyNotFound("Policy was not found")

        await connection.execute(
            """
            UPDATE policies
            SET status = 'archived'
            WHERE company_id = %s
              AND LOWER(name) = LOWER(%s)
              AND status = 'active'
              AND id <> %s
            """,
            (policy["company_id"], policy["name"], policy_id),
        )
        updated_cursor = await connection.execute(
            """
            UPDATE policies
            SET status = 'active'
            WHERE id = %s
            RETURNING
                id::text,
                name,
                company_id,
                version,
                status,
                file_id::text,
                uploaded_by
            """,
            (policy_id,),
        )
        policy = await updated_cursor.fetchone()

    await _audit_policy(user, "activate_policy", policy, request_id)
    return policy


async def search_policies(
    user: Identity,
    question: str,
    top_k: int,
    *,
    embedder: Embedder | None = None,
) -> list[PolicySearchResult]:
    """Search active policies only within the verified user's company."""

    if not can(user, Action.SEARCH_POLICIES):
        raise PolicyPermissionDenied("You cannot search policies")
    if not question.strip():
        raise PolicyInputError("Question is required")
    if type(top_k) is not int or top_k <= 0 or top_k > 50:
        raise PolicyInputError("top_k must be a whole number from 1 to 50")

    await ensure_embedding_column_size()
    queries = rewrite_queries(question)
    query_vectors = await embed_texts(
        queries, input_type="question", embedder=embedder, tenant_id=user.company_id,
    )
    settings = get_settings()
    logger.debug("rag rewritten_queries=%r threshold=%.3f", queries, settings.policy_similarity_cutoff)
    candidates: dict[int, PolicySearchResult] = {}
    async with await psycopg.AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    ) as connection:
        for query, query_vector in zip(queries, query_vectors):
            vector = _vector_literal(query_vector)
            terms = search_terms(query).split()
            lexical_query = " OR ".join(terms) if terms else query
            cursor = await connection.execute(
                """
                WITH scoped AS (
                    SELECT pc.id, pc.chunk_text, pc.page_number, pc.embedding,
                           p.id AS policy_id, p.name AS policy_name, p.version,
                           f.file_name
                    FROM policy_chunks pc
                    JOIN policies p ON p.id = pc.policy_id
                    JOIN policy_files f ON f.id = p.file_id
                    WHERE p.company_id = %s AND p.status = 'active'
                ), vector_hits AS (
                    SELECT id, ROW_NUMBER() OVER (ORDER BY embedding <=> %s::vector) AS rank,
                           1 - (embedding <=> %s::vector) AS similarity
                    FROM scoped ORDER BY embedding <=> %s::vector LIMIT %s
                ), keyword_hits AS (
                    SELECT id, ROW_NUMBER() OVER (
                        ORDER BY ts_rank_cd(to_tsvector('english', chunk_text || ' ' || policy_name),
                            websearch_to_tsquery('english', %s)) DESC
                    ) AS rank
                    FROM scoped
                    WHERE to_tsvector('english', chunk_text || ' ' || policy_name)
                        @@ websearch_to_tsquery('english', %s)
                    ORDER BY ts_rank_cd(to_tsvector('english', chunk_text || ' ' || policy_name),
                        websearch_to_tsquery('english', %s)) DESC LIMIT %s
                )
                SELECT s.id AS chunk_id, s.chunk_text AS text, s.policy_id::text AS policy_id,
                       s.policy_name, s.version, s.page_number,
                       COALESCE(substring(s.chunk_text from 'HR-POL-[0-9]{2}'),
                                (SELECT substring(prior.chunk_text from 'HR-POL-[0-9]{2}')
                                 FROM policy_chunks prior
                                 WHERE prior.policy_id = s.policy_id AND prior.id < s.id
                                   AND prior.chunk_text ~ 'HR-POL-[0-9]{2}'
                                 ORDER BY prior.id DESC LIMIT 1),
                                substring(s.file_name from 'HR-POL-[0-9]{2}'),
                                substring(s.policy_name from 'HR-POL-[0-9]{2}')) AS policy_code,
                       COALESCE(v.similarity, 0) AS similarity,
                       COALESCE(1.0 / (60 + v.rank), 0) +
                       COALESCE(1.0 / (60 + k.rank), 0) AS fusion_score,
                       k.id IS NOT NULL AS keyword_match
                FROM scoped s
                LEFT JOIN vector_hits v ON v.id = s.id
                LEFT JOIN keyword_hits k ON k.id = s.id
                WHERE v.id IS NOT NULL OR k.id IS NOT NULL
                ORDER BY fusion_score DESC LIMIT %s
                """,
                (user.company_id, vector, vector, vector, 10,
                 lexical_query, lexical_query, lexical_query, 10, 10),
            )
            for record in await cursor.fetchall():
                tokens = set(search_terms(query).split())
                haystack = (record["text"] + " " + record["policy_name"]).casefold()
                overlap = sum(token in haystack for token in tokens) / max(len(tokens), 1)
                if record["similarity"] < settings.policy_similarity_cutoff and (
                    not record["keyword_match"] or overlap < settings.policy_keyword_overlap_cutoff
                ):
                    continue
                record["rerank_score"] = float(record["fusion_score"]) + overlap / 100
                previous = candidates.get(record["chunk_id"])
                if previous is None or record["rerank_score"] > previous["rerank_score"]:
                    candidates[record["chunk_id"]] = record
    records = fuse_candidates(queries, list(candidates.values()))
    unique = []
    seen_text = set()
    for record in records:
        normalized_text = " ".join(record["text"].casefold().split())
        if normalized_text not in seen_text:
            unique.append(record)
            seen_text.add(normalized_text)
    logger.debug("rag retrieved=%s", [(row["chunk_id"], row["policy_code"], round(row["similarity"], 3), round(row["rerank_score"], 4)) for row in unique[:10]])
    ranked = await rerank(
        question, unique[:10], tenant_id=user.company_id, user_id=user.user_id,
    ) if embedder is None else unique[:10]
    return ranked[:top_k]


async def get_policy_document(
    user: Identity,
    policy_id: str,
) -> dict[str, Any]:
    """Return an original policy file from the user's own company."""

    if not can(user, Action.READ_POLICY_DOCUMENT):
        raise PolicyPermissionDenied("You cannot read policy documents")

    settings = get_settings()
    async with await psycopg.AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT
                id::text,
                name,
                company_id,
                version,
                status,
                file_id::text
            FROM policies
            WHERE id = %s AND company_id = %s
            """,
            (policy_id, user.company_id),
        )
        policy = await cursor.fetchone()
        if policy is None:
            raise PolicyNotFound("Policy was not found")
        stored_file = await read_policy_file(
            policy["file_id"],
            connection=connection,
        )
        if stored_file is None:
            raise PolicyNotFound("Policy file was not found")
    return {**policy, **stored_file}


async def list_policies(user: Identity) -> list[PolicyListItem]:
    """List policy versions from the verified user's own company."""

    if not can(user, Action.BROWSE_POLICY_LIBRARY):
        raise PolicyPermissionDenied("You cannot list policies")

    settings = get_settings()
    async with await psycopg.AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT
                id::text,
                name,
                version,
                status,
                uploaded_by,
                created_at
            FROM policies
            WHERE company_id = %s
            ORDER BY name, version DESC
            """,
            (user.company_id,),
        )
        return await cursor.fetchall()


async def active_pdf_policies(user: Identity) -> list[ActivePdfPolicy]:
    """List up to two active PDF policies to resolve a singular PDF question."""

    if not can(user, Action.SEARCH_POLICIES):
        raise PolicyPermissionDenied("You cannot search policies")
    settings = get_settings()
    async with await psycopg.AsyncConnection.connect(
        settings.database_url,
        row_factory=dict_row,
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT p.id::text AS policy_id, p.name AS policy_name,
                   p.version, f.file_name, f.raw_content
            FROM policies AS p
            JOIN policy_files AS f ON f.id = p.file_id
            WHERE p.company_id = %s AND p.status = 'active'
              AND f.file_type = %s
            ORDER BY p.name
            LIMIT 2
            """,
            (user.company_id, PDF_TYPE),
        )
        rows = await cursor.fetchall()
    return [
        {
            "policy_id": row["policy_id"],
            "policy_name": row["policy_name"],
            "version": row["version"],
            "file_name": row["file_name"],
            "section_count": sum(
                len(SECTION_HEADING.findall(text))
                for _, text in extract_pages(PolicyUpload(
                    file_name=row["file_name"],
                    content_type=PDF_TYPE,
                    content=bytes(row["raw_content"]),
                ))
            ),
        }
        for row in rows
    ]


async def active_policy_catalog(user: Identity) -> list[dict[str, Any]]:
    """Return indexed HR-POL sections, including those in a combined PDF."""

    if not can(user, Action.SEARCH_POLICIES):
        raise PolicyPermissionDenied("You cannot search policies")
    settings = get_settings()
    async with await psycopg.AsyncConnection.connect(
        settings.database_url, row_factory=dict_row,
    ) as connection:
        cursor = await connection.execute(
            """
            SELECT p.id::text AS policy_id, p.name AS policy_name, p.version,
                   f.file_name, COUNT(pc.id) AS chunk_count
            FROM policies p
            JOIN policy_files f ON f.id = p.file_id
            JOIN policy_chunks pc ON pc.policy_id = p.id
            WHERE p.company_id = %s AND p.status = 'active' AND f.file_type = %s
            GROUP BY p.id, f.file_name
            ORDER BY f.file_name
            """,
            (user.company_id, PDF_TYPE),
        )
        documents = await cursor.fetchall()
        code_cursor = await connection.execute(
            """
            SELECT DISTINCT UPPER(match.code[1]) AS policy_code,
                   p.id::text AS policy_id, p.name AS policy_name,
                   p.version, f.file_name
            FROM policies p
            JOIN policy_files f ON f.id = p.file_id
            JOIN policy_chunks pc ON pc.policy_id = p.id
            CROSS JOIN LATERAL regexp_matches(
                pc.chunk_text, 'HR-POL-[0-9]{2}', 'gi'
            ) AS match(code)
            WHERE p.company_id = %s AND p.status = 'active' AND f.file_type = %s
            ORDER BY policy_code
            """,
            (user.company_id, PDF_TYPE),
        )
        coded = await code_cursor.fetchall()
    if coded:
        from app.policies.catalog import CATALOG
        return [row for row in coded if row["policy_code"] in CATALOG]
    return documents


async def active_chunk_count(user: Identity) -> int:
    """Count searchable chunks in active policies for the verified company."""

    if not can(user, Action.SEARCH_POLICIES):
        raise PolicyPermissionDenied("You cannot search policies")
    async with await psycopg.AsyncConnection.connect(get_settings().database_url) as connection:
        cursor = await connection.execute(
            """
            SELECT COUNT(*) FROM policy_chunks pc
            JOIN policies p ON p.id = pc.policy_id
            WHERE p.company_id = %s AND p.status = 'active'
            """, (user.company_id,),
        )
        row = await cursor.fetchone()
        return row[0]


def _vector_literal(vector: list[float]) -> str:
    return "[" + ",".join(str(value) for value in vector) + "]"


async def _audit_policy(
    user: Identity,
    action: str,
    policy: PolicyRecord,
    request_id: UUID | None,
) -> None:
    await log_event(
        request_id=request_id or uuid4(),
        user_id=user.user_id,
        company_id=policy["company_id"],
        role=user.role.value,
        event_type="policy_change",
        action=action,
        result="success",
        details={
            "policy_id": policy["id"],
            "name": policy["name"],
            "version": policy["version"],
        },
    )

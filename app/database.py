import os
import uuid
from datetime import datetime, timezone

from dotenv import load_dotenv
from sqlalchemy import BigInteger, Column, DateTime, ForeignKey, LargeBinary, MetaData, String, Table, Text, UniqueConstraint, create_engine, delete, func, insert, select, text, update
from sqlalchemy.exc import SQLAlchemyError

load_dotenv()

database_url = os.getenv("DATABASE_URL")
if not database_url:
    raise RuntimeError("DATABASE_URL is missing. Add your PostgreSQL connection string to .env.")

engine = create_engine(database_url, pool_pre_ping=True)
metadata = MetaData()
users = Table(
    "users",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("email", String(254), nullable=False, unique=True),
    Column("password_hash", String(255), nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
sessions = Table(
    "sessions",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("session_id_hash", String(64), nullable=False, unique=True),
    Column("user_id", String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("expires_at", DateTime(timezone=True), nullable=False, index=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
)
uploaded_documents = Table(
    "uploaded_documents",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(255), nullable=False),
    Column("size", BigInteger, nullable=False),
    Column("status", String(20), nullable=False, default="processing"),
    Column("uploaded_at", DateTime(timezone=True), nullable=False),
    Column("content", LargeBinary, nullable=False),
    Column("owner_id", String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True, index=True),
)
google_credentials = Table(
    "google_credentials",
    metadata,
    Column("user_id", String(36), ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("token_ciphertext", LargeBinary, nullable=False),
    Column("updated_at", DateTime(timezone=True), nullable=False),
)
email_send_requests = Table(
    "gmail_email_send_requests",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("user_id", String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
    Column("request_id", String(100), nullable=False),
    Column("payload_hash", String(64), nullable=False),
    Column("status", String(20), nullable=False),
    Column("result_json", Text, nullable=True),
    Column("created_at", DateTime(timezone=True), nullable=False),
    UniqueConstraint("user_id", "request_id", name="uq_email_request_id"),
    UniqueConstraint("user_id", "payload_hash", name="uq_email_payload_once"),
)
potential_issue_reports = Table(
    "potential_issue_reports",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("user_id", String(36), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("document_id", String(36), ForeignKey("uploaded_documents.id", ondelete="CASCADE"), nullable=False, index=True),
    Column("document_name", String(255), nullable=False),
    Column("user_role", String(20), nullable=False),
    Column("summary", Text, nullable=False),
    Column("created_at", DateTime(timezone=True), nullable=False),
)


def initialize_database() -> None:
    metadata.create_all(engine)
    # create_all does not add columns to an existing table. Keep prior uploads,
    # then associate unowned legacy uploads with the first registered account.
    if engine.dialect.name == "postgresql":
        with engine.begin() as connection:
            connection.execute(
                text(
                    "ALTER TABLE uploaded_documents "
                    "ADD COLUMN IF NOT EXISTS owner_id VARCHAR(36) "
                    "REFERENCES users(id) ON DELETE SET NULL"
                )
            )


def save_issue_report(user_id: str, document_id: str, document_name: str, user_role: str, summary: str) -> str:
    report_id = str(uuid.uuid4())
    with engine.begin() as connection:
        connection.execute(insert(potential_issue_reports).values(
            id=report_id, user_id=user_id, document_id=document_id,
            document_name=document_name, user_role=user_role,
            summary=summary, created_at=datetime.now(timezone.utc),
        ))
    return report_id


def get_issue_report(report_id: str, user_id: str) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(select(
            potential_issue_reports.c.id,
            potential_issue_reports.c.document_id,
            potential_issue_reports.c.document_name,
            potential_issue_reports.c.user_role,
            potential_issue_reports.c.summary,
        ).where(
            potential_issue_reports.c.id == report_id,
            potential_issue_reports.c.user_id == user_id,
        )).mappings().first()
    return dict(row) if row else None


def save_google_credentials(user_id: str, token_ciphertext: bytes) -> None:
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        existing = connection.execute(select(google_credentials.c.user_id).where(google_credentials.c.user_id == user_id)).first()
        if existing:
            connection.execute(update(google_credentials).where(google_credentials.c.user_id == user_id).values(token_ciphertext=token_ciphertext, updated_at=now))
        else:
            connection.execute(insert(google_credentials).values(user_id=user_id, token_ciphertext=token_ciphertext, updated_at=now))


def get_google_credentials(user_id: str) -> bytes | None:
    with engine.connect() as connection:
        value = connection.execute(select(google_credentials.c.token_ciphertext).where(google_credentials.c.user_id == user_id)).scalar_one_or_none()
    return bytes(value) if value else None


def reserve_email_send(user_id: str, request_id: str, payload_hash: str) -> bool:
    """Reserve an idempotency key and identical payload before contacting Gmail."""
    now = datetime.now(timezone.utc)
    try:
        with engine.begin() as connection:
            connection.execute(insert(email_send_requests).values(
                id=str(uuid.uuid4()), user_id=user_id, request_id=request_id,
                payload_hash=payload_hash, status="sending", created_at=now,
            ))
        return True
    except Exception as exc:
        if "unique" in str(exc).lower() or "duplicate" in str(exc).lower():
            return False
        raise


def release_email_send(user_id: str, request_id: str) -> None:
    """Remove a reservation only when no Gmail tool call was started."""
    with engine.begin() as connection:
        connection.execute(delete(email_send_requests).where(
            email_send_requests.c.user_id == user_id,
            email_send_requests.c.request_id == request_id,
            email_send_requests.c.status == "sending",
        ))


def finish_email_send(user_id: str, request_id: str, status: str, result_json: str | None = None) -> None:
    with engine.begin() as connection:
        connection.execute(update(email_send_requests).where(
            email_send_requests.c.user_id == user_id,
            email_send_requests.c.request_id == request_id,
        ).values(status=status, result_json=result_json))


def create_user(email: str, password_hash: str) -> str:
    user_id = str(uuid.uuid4())
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        existing_count = connection.execute(select(func.count()).select_from(users)).scalar_one()
        connection.execute(
            insert(users).values(
                id=user_id,
                email=email,
                password_hash=password_hash,
                created_at=now,
            )
        )
        if existing_count == 0:
            connection.execute(
                update(uploaded_documents)
                .where(uploaded_documents.c.owner_id.is_(None))
                .values(owner_id=user_id)
            )
    return user_id


def get_user_by_email(email: str) -> dict | None:
    with engine.connect() as connection:
        row = connection.execute(
            select(users.c.id, users.c.email, users.c.password_hash).where(users.c.email == email)
        ).mappings().first()
    return dict(row) if row else None


def update_user_password_hash(user_id: str, password_hash: str) -> None:
    with engine.begin() as connection:
        connection.execute(update(users).where(users.c.id == user_id).values(password_hash=password_hash))


def create_session(user_id: str, session_id_hash: str, expires_at: datetime) -> None:
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        connection.execute(delete(sessions).where(sessions.c.expires_at <= now))
        connection.execute(
            insert(sessions).values(
                id=str(uuid.uuid4()),
                session_id_hash=session_id_hash,
                user_id=user_id,
                expires_at=expires_at,
                created_at=now,
            )
        )


def get_session_user(session_id_hash: str) -> str | None:
    now = datetime.now(timezone.utc)
    with engine.begin() as connection:
        row = connection.execute(
            select(sessions.c.user_id, sessions.c.expires_at)
            .where(sessions.c.session_id_hash == session_id_hash)
        ).mappings().first()
        if not row:
            return None
        if row["expires_at"] <= now:
            connection.execute(delete(sessions).where(sessions.c.session_id_hash == session_id_hash))
            return None
        return row["user_id"]


def delete_session(session_id_hash: str) -> None:
    with engine.begin() as connection:
        connection.execute(delete(sessions).where(sessions.c.session_id_hash == session_id_hash))


def save_document(name: str, content: bytes, owner_id: str | None = None) -> tuple[str, datetime]:
    document_id = str(uuid.uuid4())
    uploaded_at = datetime.now(timezone.utc)
    with engine.begin() as connection:
        connection.execute(
            insert(uploaded_documents).values(
                id=document_id,
                name=name,
                size=len(content),
                status="processing",
                uploaded_at=uploaded_at,
                content=content,
                owner_id=owner_id,
            )
        )
    return document_id, uploaded_at


def set_document_status(document_id: str, status: str) -> None:
    with engine.begin() as connection:
        connection.execute(
            update(uploaded_documents)
            .where(uploaded_documents.c.id == document_id)
            .values(status=status)
        )


def delete_document(document_id: str, owner_id: str) -> bool:
    """Delete one document only when it belongs to the requesting account."""
    with engine.begin() as connection:
        result = connection.execute(
            delete(uploaded_documents).where(
                uploaded_documents.c.id == document_id,
                uploaded_documents.c.owner_id == owner_id,
            )
        )
    return result.rowcount > 0


def list_documents(owner_id: str | None = None) -> list[dict]:
    with engine.connect() as connection:
        statement = select(
                uploaded_documents.c.id,
                uploaded_documents.c.name,
                uploaded_documents.c.size,
                uploaded_documents.c.status,
                uploaded_documents.c.uploaded_at,
                uploaded_documents.c.owner_id,
            )
        if owner_id is not None:
            statement = statement.where(uploaded_documents.c.owner_id == owner_id)
        rows = connection.execute(statement.order_by(uploaded_documents.c.uploaded_at.desc())).mappings().all()
    return [dict(row) for row in rows]


def list_user_ids() -> list[str]:
    with engine.connect() as connection:
        rows = connection.execute(select(users.c.id)).scalars().all()
    return list(rows)


def get_document(document_id: str, owner_id: str | None = None) -> dict | None:
    with engine.connect() as connection:
        statement = select(
                uploaded_documents.c.id,
                uploaded_documents.c.name,
                uploaded_documents.c.status,
            ).where(uploaded_documents.c.id == document_id)
        if owner_id is not None:
            statement = statement.where(uploaded_documents.c.owner_id == owner_id)
        row = connection.execute(statement).mappings().first()
    return dict(row) if row else None


def get_document_content(document_id: str, owner_id: str | None = None) -> dict | None:
    with engine.connect() as connection:
        statement = select(
                uploaded_documents.c.id,
                uploaded_documents.c.name,
                uploaded_documents.c.status,
                uploaded_documents.c.content,
            ).where(uploaded_documents.c.id == document_id)
        if owner_id is not None:
            statement = statement.where(uploaded_documents.c.owner_id == owner_id)
        row = connection.execute(statement).mappings().first()
    return dict(row) if row else None


def close_database() -> None:
    engine.dispose()


__all__ = [
    "SQLAlchemyError",
    "close_database",
    "create_session",
    "create_user",
    "delete_session",
    "delete_document",
    "get_document",
    "get_document_content",
    "get_session_user",
    "get_user_by_email",
    "initialize_database",
    "list_documents",
    "list_user_ids",
    "save_document",
    "set_document_status",
    "update_user_password_hash",
]

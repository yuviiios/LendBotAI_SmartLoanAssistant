"""Persist the graph at user-visible boundaries. A revision guards every transition."""
import json
import os
import time
from functools import lru_cache
from hashlib import sha256
from uuid import uuid4

from sqlalchemy import Column, Float, LargeBinary, Integer, JSON, MetaData, String, Table, create_engine, select, update
from app.services.migrations import migrate
from sqlalchemy.exc import IntegrityError
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.dialects.sqlite import insert as sqlite_insert

metadata = MetaData()
applications = Table("loan_applications", metadata,
    Column("id", String(36), primary_key=True),
    Column("request_key", String(128), unique=True, nullable=False),
    Column("revision", Integer, nullable=False),
    Column("updated_at", Float, nullable=False, server_default="0"),
    Column("inputs", JSON, nullable=False),
    Column("decision", JSON),
)


application_retries = Table("application_retries", metadata,
    Column("fingerprint", String(64), primary_key=True),
    Column("request_key", String(128), nullable=False),
    Column("expires_at", Float, nullable=False, index=True),
)
RETRY_WINDOW_SECONDS = 300


letters = Table("sanction_documents", metadata,
    Column("id", String(36), primary_key=True), Column("pdf", LargeBinary, nullable=False))


def read_letter(application_id):
    with database().connect() as conn:
        return conn.execute(select(letters.c.pdf).where(letters.c.id == application_id)).scalar_one_or_none()


@lru_cache
def engine(url: str):
    db = create_engine(url, pool_pre_ping=True)
    with db.begin() as conn:
        # Concurrent cold starts must agree on the schema before accepting a turn.
        if db.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        elif db.dialect.name == "postgresql":
            conn.exec_driver_sql("SELECT pg_advisory_xact_lock(76120419)")
        metadata.create_all(conn)
        migrate(conn)
    return db


def database():
    url = os.getenv("DATABASE_URL", "sqlite:///lendbot.db")
    if url.startswith(("postgres://", "postgresql://")):
        url = "postgresql+psycopg://" + url.split("://", 1)[1]
    return engine(url)


def load_application(application_id):
    with database().connect() as conn:
        return conn.execute(select(applications).where(applications.c.id == application_id)).mappings().first()


def recent_request_key(inputs):
    """Deduplicate legacy submissions of the same terms by an established browser."""
    fingerprint = sha256(json.dumps(inputs, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    db = database()
    now = time.time()
    request_key = str(uuid4())
    expires_at = now + RETRY_WINDOW_SECONDS
    insert = postgres_insert if db.dialect.name == "postgresql" else sqlite_insert
    statement = insert(application_retries).values(fingerprint=fingerprint, request_key=request_key,
                                                  expires_at=expires_at)
    with db.begin() as conn:
        conn.execute(statement.on_conflict_do_update(
            index_elements=[application_retries.c.fingerprint],
            set_={"request_key": request_key, "expires_at": expires_at},
            where=application_retries.c.expires_at <= now,
        ))
        return conn.scalar(select(application_retries.c.request_key)
                           .where(application_retries.c.fingerprint == fingerprint))


def open_application(inputs, request_key):
    key = request_key or str(uuid4())
    application_id = str(uuid4())
    try:
        with database().begin() as conn:
            conn.execute(applications.insert().values(id=application_id, request_key=key,
                         revision=0, inputs=inputs, updated_at=time.time()))
    except IntegrityError:
        with database().connect() as conn:
            row = conn.execute(select(applications).where(applications.c.request_key == key)).mappings().one()
            if row["inputs"] != inputs:
                raise ValueError("This request ID already belongs to different terms.")
            return row
    return load_application(application_id)


def save_decision(row, decision, pdf=None):
    with database().begin() as conn:
        changed = conn.execute(update(applications).where(applications.c.id == row["id"],
                     applications.c.revision == row["revision"]).values(
                     decision=decision, revision=row["revision"] + 1, updated_at=time.time()))
        if changed.rowcount and pdf is not None:
            conn.execute(letters.insert().values(id=row["id"], pdf=pdf))
    return load_application(row["id"])["decision"]


def claim_salary_resume(row, digest):
    """Claim one HOLD revision before resuming its underwriting graph."""
    current = load_application(row["id"])
    if not current or current["revision"] != row["revision"]:
        return current, False
    decision = current["decision"]
    status = decision.get("result", {}).get("status")
    in_progress = decision.get("resume_status") == "PROCESSING"
    expired = decision.get("resume_started_at", 0) < time.time() - 60
    same_digest = decision.get("resume_digest") == digest
    if status != "HOLD" or (in_progress and (not same_digest or not expired)):
        return current, False
    claimed = dict(decision, resume_digest=digest, resume_status="PROCESSING", resume_started_at=time.time())
    with database().begin() as conn:
        changed = conn.execute(update(applications).where(
            applications.c.id == row["id"], applications.c.revision == row["revision"],
            applications.c.decision["result"]["status"].as_string() == "HOLD",
        ).values(decision=claimed, revision=row["revision"] + 1, updated_at=time.time()))
    if changed.rowcount:
        return load_application(row["id"]), True
    return load_application(row["id"]), False


def release_salary_resume(row, digest):
    """Release a failed graph attempt so a customer can retry the same slip."""
    decision = dict(row["decision"])
    if decision.get("resume_digest") != digest or decision.get("resume_status") != "PROCESSING":
        return load_application(row["id"])
    decision["resume_status"] = "RETRYABLE"
    decision.pop("resume_started_at", None)
    with database().begin() as conn:
        conn.execute(update(applications).where(
            applications.c.id == row["id"], applications.c.revision == row["revision"],
            applications.c.decision["resume_digest"].as_string() == digest,
        ).values(decision=decision, revision=row["revision"] + 1, updated_at=time.time()))
    return load_application(row["id"])


def cancel_pending(application_id):
    while row := load_application(application_id):
        decision = row["decision"]
        if not decision or decision["result"]["status"] != "HOLD":
            return decision
        decision = save_decision(row, {"application_id": application_id, "stage": "CREDIT",
                            "result": {"status": "CANCELLED", "reason": "Customer changed or cancelled the application."}})
        if decision["result"]["status"] != "HOLD":
            return decision
    return None

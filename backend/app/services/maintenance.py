"""Remove expired demo records and their sanction letters."""
import asyncio
import time

from sqlalchemy import delete, select, update
from sqlalchemy.exc import SQLAlchemyError

from app.core.logger import StructuredLogger
from app.services.applications import application_retries, applications, database, letters
from app.services.session_store import chats

logger = StructuredLogger("Maintenance")
BATCH_SIZE = 500


def purge_expired_records(retention_days):
    now = time.time()
    cutoff = now - retention_days * 86400
    db = database()
    with db.begin() as conn:
        if db.dialect.name == "sqlite":
            conn.exec_driver_sql("BEGIN IMMEDIATE")
        # Old versions can write rows without timestamps during a rolling deploy.
        for table in (applications, chats):
            conn.execute(update(table).where(table.c.updated_at == 0).values(updated_at=now))
        conn.execute(delete(application_retries).where(application_retries.c.expires_at <= now))

        stale_chats = select(chats.c.id).where(chats.c.updated_at < cutoff, chats.c.busy_until <= now)
        conn.execute(delete(chats).where(chats.c.id.in_(stale_chats.limit(BATCH_SIZE).with_for_update())))

        active_chat = select(chats.c.id).where(
            chats.c.updated_at >= cutoff,
            chats.c.state["application_id"].as_string() == applications.c.id,
        ).exists()
        stale_applications = select(applications.c.id).where(
            applications.c.updated_at < cutoff, ~active_chat,
        ).limit(BATCH_SIZE).with_for_update()
        ids = conn.scalars(stale_applications).all()
        if ids:
            conn.execute(delete(letters).where(letters.c.id.in_(ids)))
            conn.execute(delete(applications).where(applications.c.id.in_(ids)))


async def maintain_database(days):
    if days <= 0:
        return
    while True:
        try:
            await asyncio.to_thread(purge_expired_records, days)
        except SQLAlchemyError as exc:
            logger.info("database_cleanup_failed", error_type=type(exc).__name__)
        await asyncio.sleep(3600)

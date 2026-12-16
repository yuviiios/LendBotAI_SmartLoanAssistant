"""Apply additive schema changes inside the database initialization lock."""
from time import time

from sqlalchemy import Column, Integer, MetaData, Table, inspect, select, text


versions = Table("lendbot_schema_versions", MetaData(), Column("version", Integer, primary_key=True))


def add_retention_timestamps(conn):
    inspector = inspect(conn)
    for table in ("loan_applications", "loan_chats"):
        if not inspector.has_table(table):
            continue
        if "updated_at" not in {column["name"] for column in inspector.get_columns(table)}:
            conn.execute(text(f"ALTER TABLE {table} ADD COLUMN updated_at DOUBLE PRECISION NOT NULL DEFAULT 0"))
        conn.execute(text(f"UPDATE {table} SET updated_at = :now WHERE updated_at = 0"), {"now": time()})
        conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_updated_at ON {table} (updated_at)"))


def migrate(conn):
    versions.create(conn, checkfirst=True)
    applied = set(conn.scalars(select(versions.c.version)))
    for version, migration in ((1, add_retention_timestamps),):
        if version not in applied:
            migration(conn)
            conn.execute(versions.insert().values(version=version))

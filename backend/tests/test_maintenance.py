from time import time

from sqlalchemy import create_engine, inspect, select

from app.services.applications import applications, database, letters
from app.services.maintenance import purge_expired_records
from app.services.migrations import migrate, versions
from app.services.session_store import chats


def test_retention_preserves_recent_and_active_chat_applications():
    now = time()
    old = now - 31 * 86400
    with database().begin() as conn:
        for key, updated in (("old", old), ("linked", old), ("recent", now), ("rolling-upgrade", 0)):
            conn.execute(applications.insert().values(id=key, request_key=key, updated_at=updated,
                                                     revision=1, inputs={}))
            conn.execute(letters.insert().values(id=key, pdf=b"test"))
        for key, ref, updated, busy in (
            ("old", "old", old, 0), ("active", "linked", now, 0), ("busy", None, old, now + 60),
        ):
            conn.execute(chats.insert().values(id=key, state={"application_id": ref}, history=[],
                                               revision=1, busy_until=busy, updated_at=updated))

    purge_expired_records(30)
    with database().connect() as conn:
        assert set(conn.scalars(select(chats.c.id))) == {"active", "busy"}
        expected = {"linked", "recent", "rolling-upgrade"}
        assert set(conn.scalars(select(applications.c.id))) == expected
        assert set(conn.scalars(select(letters.c.id))) == expected


def test_retention_migration_preserves_existing_rows_and_is_repeatable():
    old_schema = create_engine("sqlite://")
    with old_schema.begin() as conn:
        for table in ("loan_applications", "loan_chats"):
            conn.exec_driver_sql(f"CREATE TABLE {table} (id VARCHAR(36) PRIMARY KEY)")
            conn.exec_driver_sql(f"INSERT INTO {table} (id) VALUES ('existing')")
        migrate(conn)
        for table in ("loan_applications", "loan_chats"):
            assert conn.exec_driver_sql(f"SELECT id, updated_at FROM {table}").one()[0] == "existing"
            assert conn.exec_driver_sql(f"SELECT updated_at FROM {table}").scalar_one() > 0
            assert any(index["column_names"] == ["updated_at"] for index in inspect(conn).get_indexes(table))
        migrate(conn)
        assert conn.scalars(select(versions.c.version)).all() == [1]
    old_schema.dispose()

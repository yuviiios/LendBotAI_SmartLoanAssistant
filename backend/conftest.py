import sys
import os
from uuid import uuid4

# Add the backend root directory to Python's path so that
# "from app.agents.xxx import xxx" works in all test files.
# Without this, pytest runs from inside the tests/ folder and
# can't find the app/ package — hence ModuleNotFoundError: No module named 'app'
sys.path.insert(0, os.path.dirname(__file__))

import pytest


@pytest.fixture(autouse=True)
def temporary_database(tmp_path, monkeypatch):
    from app.services.access import _counts
    _counts.clear()
    if not (postgres_url := os.getenv("LENDBOT_TEST_POSTGRES_URL")):
        monkeypatch.setenv("DATABASE_URL", "sqlite:///" + (tmp_path / "applications.db").as_posix())
        yield
        return

    from sqlalchemy import create_engine, make_url
    from app.services.applications import engine
    schema = "test_" + uuid4().hex
    admin = create_engine(postgres_url)
    with admin.begin() as conn:
        conn.exec_driver_sql(f"CREATE SCHEMA {schema}")
    url = make_url(postgres_url).update_query_dict({"options": f"-csearch_path={schema}"})
    test_url = url.render_as_string(hide_password=False)
    monkeypatch.setenv("DATABASE_URL", test_url)
    db = engine(test_url)
    try:
        yield
    finally:
        db.dispose()
        engine.cache_clear()
        with admin.begin() as conn:
            conn.exec_driver_sql(f"DROP SCHEMA {schema} CASCADE")
        admin.dispose()

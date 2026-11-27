"""pytest 全局夹具：所有测试指向独立的 highway101_test 数据库。"""
import os

os.environ["DATABASE_URL"] = (
    "postgresql+psycopg://ccdev:ccdev@127.0.0.1:5432/highway101_test"
)
os.environ.setdefault("JWT_SECRET", "test-secret")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.db import Base, SessionLocal, engine  # noqa: E402
from app.main import app  # noqa: E402
from app.seed import seed_baseline  # noqa: E402


@pytest.fixture()
def db():
    Base.metadata.drop_all(bind=engine)
    Base.metadata.create_all(bind=engine)
    session = SessionLocal()
    seed_baseline(session)
    try:
        yield session
    finally:
        session.close()


@pytest.fixture()
def client(db):
    return TestClient(app)


@pytest.fixture()
def auth(client):
    tokens = {}

    def login(username: str, password: str = "test1234"):
        r = client.post("/api/auth/login", json={"username": username, "password": password})
        assert r.status_code == 200, r.text
        token = r.json()["token"]
        headers = {"Authorization": f"Bearer {token}"}
        tokens[username] = headers
        return headers

    login("dispatcher")
    login("field")
    login("crew")
    login("crew3")
    login("reviewer")

    def headers(role: str):
        return tokens[role]

    headers.login = login
    return headers

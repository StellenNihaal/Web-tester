"""Name and password of the signed-in user, changed under Settings."""
import uuid

import pytest
from fastapi.testclient import TestClient

from app.database.session import SessionLocal
from app.main import app
from app.models.reporting import AuditLog
from app.models.user import User

OLD, NEW = "OldPassword1!", "NewPassword2!"


@pytest.fixture
def person():
    """A new account, signed in on one device."""
    email = f"account-{uuid.uuid4().hex[:10]}@example.com"
    device = TestClient(app)
    assert device.post("/api/v1/auth/register", json={"email": email, "password": OLD, "full_name": "Robin"}).status_code == 201
    yield email, device
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).one()
        db.query(AuditLog).filter(AuditLog.user_id == user.id).delete()
        db.delete(user)
        db.commit()


def _login(email: str, password: str) -> tuple[int, TestClient]:
    device = TestClient(app)
    return device.post("/api/v1/auth/login", json={"email": email, "password": password}).status_code, device


def _actions(email: str) -> list[AuditLog]:
    with SessionLocal() as db:
        user = db.query(User).filter(User.email == email).one()
        return db.query(AuditLog).filter(AuditLog.user_id == user.id).all()


def test_the_name_can_be_changed_and_nothing_else(person) -> None:
    email, device = person
    answer = device.patch("/api/v1/auth/me", json={"full_name": "  Robin Example ", "role": "admin", "email": "other@example.com"})
    assert answer.status_code == 200
    me = device.get("/api/v1/auth/me").json()
    assert (me["full_name"], me["role"], me["email"]) == ("Robin Example", "tester", email)
    assert device.patch("/api/v1/auth/me", json={"full_name": "   "}).status_code == 422


def test_a_new_password_ends_the_other_sessions_only(person) -> None:
    email, device = person
    _, other = _login(email, OLD)
    assert other.get("/api/v1/auth/me").status_code == 200

    answer = device.post("/api/v1/auth/password", json={"current_password": OLD, "new_password": NEW})
    assert answer.status_code == 200
    assert OLD not in answer.text and NEW not in answer.text and "hashed_password" not in answer.text

    assert device.get("/api/v1/auth/me").status_code == 200
    assert other.get("/api/v1/auth/me").status_code == 401
    assert _login(email, OLD)[0] == 401
    assert _login(email, NEW)[0] == 200
    logged = _actions(email)
    assert "auth.password_changed" in [a.action for a in logged]
    assert all(NEW not in str(a.metadata_json) for a in logged)


@pytest.mark.parametrize(
    ("current", "new", "status"), [("Wrong-password1", NEW, 400), (OLD, OLD, 400), (OLD, "Tiny1!", 422)], ids=["wrong", "same", "short"]
)
def test_a_refused_password_changes_nothing(person, current: str, new: str, status: int) -> None:
    email, device = person
    answer = device.post("/api/v1/auth/password", json={"current_password": current, "new_password": new})
    assert answer.status_code == status
    assert current not in answer.text and new not in answer.text
    assert device.get("/api/v1/auth/me").status_code == 200
    assert _login(email, OLD)[0] == 200

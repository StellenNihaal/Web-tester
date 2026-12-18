from fastapi.testclient import TestClient

from app.database.session import SessionLocal
from app.models.reporting import AuditLog
from app.models.user import User


def test_register_login_me_and_logout_session_cookie(client: TestClient) -> None:
    email = "session.user@example.com"
    password = "StrongPassword123!"

    # Clean up if leftover
    db = SessionLocal()
    try:
        old = db.query(User).filter(User.email == email).first()
        if old:
            db.query(AuditLog).filter(AuditLog.user_id == old.id).delete()
            db.delete(old)
            db.commit()
    finally:
        db.close()

    try:
        # 1. Register creates user and sets HttpOnly wt_session cookie
        reg = client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password, "full_name": "Session User"},
        )
        assert reg.status_code == 201
        assert reg.json()["user"]["email"] == email
        assert "hashed_password" not in reg.text
        assert "wt_session" in reg.cookies

        # Duplicate email rejected
        dup = client.post(
            "/api/v1/auth/register",
            json={"email": email, "password": password},
        )
        assert dup.status_code == 409

        # 2. Invalid password rejected
        bad_login = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": "WrongPassword!"},
        )
        assert bad_login.status_code == 401

        # 3. Valid login sets wt_session cookie and /me resolves authenticated user
        login = client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
        assert login.status_code == 200
        assert "wt_session" in login.cookies

        me = client.get("/api/v1/auth/me")
        assert me.status_code == 200
        assert me.json()["email"] == email

        # 4. Tampered session cookie returns 401
        client.cookies.clear()
        client.cookies.set("wt_session", "tampered.token")
        bad_me = client.get("/api/v1/auth/me")
        assert bad_me.status_code == 401

        # 5. Logout clears cookie
        logout = client.post("/api/v1/auth/logout")
        assert logout.status_code == 200
        assert logout.json()["status"] == "logged_out"
    finally:
        db = SessionLocal()
        try:
            u = db.query(User).filter(User.email == email).first()
            if u:
                db.query(AuditLog).filter(AuditLog.user_id == u.id).delete()
                db.delete(u)
                db.commit()
        finally:
            db.close()


def test_register_refused_when_signup_is_switched_off(client: TestClient, monkeypatch) -> None:
    from app.config import settings

    email = "closed_signup_user@example.com"
    monkeypatch.setattr(settings, "SIGNUP_OPEN", False)
    res = client.post("/api/v1/auth/register", json={"email": email, "password": "Secret123!x"})
    assert res.status_code == 403
    assert "switched off" in res.json()["error"]["message"]
    assert "wt_session" not in res.cookies
    db = SessionLocal()
    try:
        assert db.query(User).filter(User.email == email).first() is None
    finally:
        db.close()

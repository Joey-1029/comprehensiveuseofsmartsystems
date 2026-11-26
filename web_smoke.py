"""Run the Web acceptance checks against an isolated SeekDB instance."""
from pathlib import Path
from tempfile import TemporaryDirectory

import pylibseekdb as db

from web import create_app, g, query, store_password


def run():
    app = create_app(db.connect, "test-only", lambda connection, term: [1, 9])
    app.testing = True
    with app.app_context():
        g.db = db.connect()
        try:
            for name in ("schema.sql", "seed.sql"):
                for statement in Path(__file__).with_name(name).read_text(encoding="utf-8").split(";"):
                    if statement.strip():
                        query(statement)
            query("CREATE TABLE web_credentials (user_id BIGINT PRIMARY KEY, password_hash VARCHAR(255) NOT NULL)")
            for user in (1, 2, 3):
                store_password(user, "test-password")
            g.db.commit()
        finally:
            g.db.close()

    def csrf(client):
        with client.session_transaction() as state:
            return state["csrf"]

    def login(username):
        client = app.test_client()
        assert client.get("/api/me/loans").status_code == 401
        assert client.get("/login").status_code == 200
        data = dict(username=username, password="wrong", csrf=csrf(client))
        assert client.post("/login", data=data).status_code == 401
        data["password"] = "test-password"
        response = client.post("/login", data=data, follow_redirects=True)
        assert response.status_code == 200 and "图书目录" in response.text
        return client

    def post(client, path, **data):
        return client.post(path, json=data, headers={"X-CSRF-Token": csrf(client)})

    admin, first, second = map(login, ("admin", "reader_a", "reader_b"))

    def search():
        response = first.get("/api/books/search", query_string={"q": "怎么理解事务"})
        assert response.status_code == 200
        return [(book["id"], book["available"]) for book in response.json]

    def form(client, path, **data):
        return client.post(path, data=dict(data, csrf=csrf(client)))

    assert form(admin, "/admin/books", id=9, title="隐私测试", author_id=1,
                category_id=1, total=1).status_code == 302
    assert form(admin, "/admin/readers", id=4, username="reader_c",
                password="test-password", active=1).status_code == 302
    login("reader_c")
    assert form(admin, "/admin/readers", mode="edit", id=4, username="reader_c").status_code == 302
    for path in ("/search", "/me/loans", "/admin/books", "/admin/readers", "/admin/loans"):
        assert admin.get(path).status_code == 200
    for path in ("/admin/books", "/admin/readers", "/admin/loans"):
        assert first.get(path).status_code == 403
    for path in ("/admin/books", "/admin/readers"):
        assert form(first, path).status_code == 403
    assert admin.post("/api/loans", json={}).status_code == 403
    assert post(first, "/api/loans", actor_id=1, reader_id=2, book_id=1).status_code == 403
    assert post(admin, "/api/loans", reader_id="2 OR 1=1", book_id=1).status_code == 400
    assert search() == [(1, 1)]
    assert form(admin, "/admin/books", mode="delete", id=9).status_code == 302
    assert "数据库事务入门" in first.get("/?title=事务&author=作者甲&category=1").text
    assert "星际漫游" not in first.get("/?title=事务&author=作者甲&category=1").text
    result = post(admin, "/api/loans", reader_id=2, book_id=1)
    assert result.status_code == 201, result.text
    loan = result.json["id"]
    assert search() == [(1, 0)]
    assert form(admin, "/admin/books", mode="delete", id=1).status_code == 409
    assert post(admin, "/api/loans", reader_id=3, book_id=1).status_code == 409
    assert first.get("/api/me/loans?reader_id=3").json[0]["id"] == loan
    assert second.get("/api/me/loans?reader_id=2").json == []
    assert post(second, f"/api/loans/{loan}/close", actor_id=1).status_code == 403
    assert post(admin, f"/api/loans/{loan}/renew").status_code == 200
    assert post(admin, f"/api/loans/{loan}/close").status_code == 200
    assert search() == [(1, 1)]
    result = post(admin, "/api/loans", reader_id=3, book_id=1)
    assert result.status_code == 201
    assert post(admin, f"/api/loans/{result.json['id']}/close", status="damaged").status_code == 200
    assert search() == [(1, 0)]
    assert form(first, "/logout").status_code == 302
    assert first.get("/api/me/loans").status_code == 401


if __name__ == "__main__":
    with TemporaryDirectory(prefix="library-web-") as directory:
        db.open(directory)
        try:
            run()
        finally:
            db.close()
    print("PASS: Web authentication, authorization, input, staff management, search and loan lifecycle")

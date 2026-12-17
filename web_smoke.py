"""Run the Web acceptance checks against an isolated SeekDB instance."""
import argparse
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import pylibseekdb as db

from search import Embedder, SearchError, semantic_search
from web import create_app


def run(model=None):
    def encode(texts):
        return [
            [1.0, 0.0] + [0.0] * 510 if "事务" in text else [0.0, 1.0] + [0.0] * 510
            for text in texts
        ]

    encoder = Embedder(model) if model else encode
    title_query = "想借一本讲并发控制和事务回滚的书"

    def search_hook(connection, term, *, candidate_ids):
        if term == "数据库":
            raise SearchError("Simulated model failure")
        return semantic_search(connection, term, encoder=encoder, candidate_ids=candidate_ids)

    app = create_app(db.connect, "test-only", search_hook)
    app.testing = True
    def csrf(client):
        with client.session_transaction() as state:
            return state["csrf"]

    def login(username):
        client = app.test_client()
        # 普通菜单访问来自本站。下面再单独模拟地址栏粘贴和跨站打开。
        client.environ_base["HTTP_SEC_FETCH_SITE"] = "same-origin"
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
        response = first.get("/api/books/search", query_string={"q": title_query})
        assert response.status_code == 200
        assert response.json[0]["id"] == 1, response.json
        return [(book["id"], book["available"]) for book in response.json if book["id"] == 1]

    def form(client, path, **data):
        return client.post(path, data=dict(data, csrf=csrf(client)))

    assert form(admin, "/admin/books", id=9, title="隐私测试", author_id=1,
                category_id=1, total=1).status_code == 302
    assert form(admin, "/admin/readers", id=4, username="reader_c",
                password="test-password", active=1).status_code == 302
    # 新账号只在临时库中创建；验证复制入口、注册、越权拦截、本人借书和管理员归还。
    guest = app.test_client()
    assert guest.get("/").location == "/login"
    assert "注册读者账号" in guest.get("/login").text
    assert guest.get("/register").status_code == 200
    signup = dict(username="self_reader", password="test-password", role="admin", id=1)
    assert guest.post("/register", data=signup).status_code == 403
    assert form(guest, "/register", **signup, confirm="mismatch").status_code == 400
    assert form(guest, "/register", **signup, confirm="test-password").location == "/login"
    assert form(guest, "/register", **signup, confirm="test-password").status_code == 409
    reader = login("self_reader")
    assert reader.get("/").location == "/login"
    direct = {"Sec-Fetch-Site": "none", "Sec-Fetch-Mode": "navigate", "Accept": "text/html"}
    for client, path in ((reader, "/me/loans"), (reader, "/catalog"),
                         (reader, "/search?q=事务"), (admin, "/admin/loans"),
                         (admin, "/admin/readers"), (reader, "/api/me/loans")):
        assert client.get(path).status_code == 200
        response = client.get(path, headers=direct)
        assert response.status_code == 302 and response.location == "/login"
        assert "no-store" in response.headers["Cache-Control"]
        assert "登录图书馆" in client.get(path, headers=direct, follow_redirects=True).text
        assert client.get(path, headers={"Sec-Fetch-Site": "cross-site"}).location == "/login"
        assert client.get(path).status_code == 200
    reader.environ_base.pop("HTTP_SEC_FETCH_SITE")
    assert reader.get("/me/loans").location == "/login"
    assert reader.get("/me/loans", headers={"Referer":"http://localhost/catalog"}).status_code == 200
    reader.environ_base["HTTP_SEC_FETCH_SITE"] = "same-origin"
    assert "复制登录链接" not in reader.get("/login").text
    assert "登录图书馆" in reader.get("/login").text
    assert reader.get("/admin/loans").status_code == 403
    assert "立即借阅" in reader.get("/catalog").text
    assert "立即借阅" in reader.get("/search").text
    assert form(reader, "/me/loans", reader_id=2, book_id=2).status_code == 403
    assert form(reader, "/me/loans", book_id=9).status_code == 409
    assert form(reader, "/me/loans", book_id=2).location == "/me/loans"
    assert form(reader, "/me/loans", book_id=2).status_code == 409
    own = reader.get("/api/me/loans").json
    assert len(own) == 1 and own[0]["reader"] == "self_reader"
    assert first.get("/api/me/loans").json == []
    assert form(admin, "/me/loans", book_id=2).status_code == 403
    # 自助还书：验证本人操作、重复请求、库存和历史记录，以及伪造结案状态的拦截。
    target = f"/me/loans/{own[0]['id']}/return"
    assert target in reader.get("/me/loans").text
    assert reader.post(target).status_code == 403
    assert form(first, target).status_code == 409
    assert form(reader, target, status="lost").status_code == 403
    def stock():
        return next(b["available"] for b in reader.get("/api/books/search").json if b["id"] == 2)
    # 读者自助延期：非法天数、他人记录、过期和第二次申请都不允许。
    from email.utils import parsedate_to_datetime
    from unittest.mock import patch
    from datetime import datetime, timedelta
    renew_path = f"/me/loans/{own[0]['id']}/renew"
    assert renew_path in reader.get("/me/loans").text
    assert form(first, renew_path, days=14).status_code == 409
    assert reader.post(renew_path, data={"days": 14}).status_code == 403
    for invalid in (0, 15, -1, "1.5"):
        assert form(reader, renew_path, days=invalid).status_code == 400
    with patch("loans._now", return_value=datetime(2099, 1, 1)):
        assert "已逾期" in reader.get("/me/loans").text
        assert form(reader, renew_path, days=1).status_code == 409
    assert form(reader, renew_path, days=14).location == "/me/loans"
    updated = reader.get("/api/me/loans").json[0]
    assert updated["renewals"] == 1
    assert parsedate_to_datetime(updated["due_at"]) - parsedate_to_datetime(own[0]["due_at"]) == timedelta(days=14)
    assert "不能再次延期" in reader.get("/me/loans").text
    assert form(reader, renew_path, days=1).status_code == 409
    assert post(admin, f"/api/loans/{own[0]['id']}/renew").status_code == 409
    assert stock() == 2
    assert form(reader, target).location == "/me/loans"
    history = reader.get("/me/loans").text
    assert "还书成功" in history and "已归还" in history and target not in history
    assert form(reader, target).status_code == 409
    assert form(admin, f"/api/loans/{own[0]['id']}/close").status_code == 409
    assert stock() == 3
    assert form(reader, renew_path, days=1).status_code == 409
    third = login("reader_c")
    assert form(admin, "/admin/readers", mode="edit", id=4, username="reader_c").status_code == 302
    assert third.get("/api/me/loans").status_code == 401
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
    for category, label in ((1, "计算机"), (2, "文学")):
        response = first.get("/api/books/search", query_string={"q": title_query, "category": category})
        assert response.status_code == 200
        assert all(book["category"] == label for book in response.json)
        assert any(book["id"] == 1 for book in response.json) == (category == 1)
    assert "自然科学" in first.get("/search").text
    fallback = first.get("/api/books/search?q=数据库")
    assert fallback.status_code == 200
    assert fallback.headers["X-Library-Search-Mode"] == "keyword-fallback"
    assert "已显示关键词搜索结果" in first.get("/search?q=数据库").text
    assert form(admin, "/admin/books", mode="delete", id=9).status_code == 302
    assert "数据库事务入门" in first.get("/?title=事务&author=作者甲&category=1").text
    assert "星际漫游" not in first.get("/?title=事务&author=作者甲&category=1").text
    result = post(admin, "/api/loans", reader_id=2, book_id=1)
    assert result.status_code == 201, result.text
    loan = result.json["id"]
    assert search() == [(1, 0)]
    assert all(
        book["id"] != 1 for book in first.get(
            "/api/books/search", query_string={"q": title_query, "available": 1},
        ).json
    )
    assert "不可借" in first.get("/search", query_string={"q": title_query}).text
    history = first.get("/me/loans").text
    assert "北京时间" in history and "借阅中" in history
    convert = app.jinja_env.filters["beijing_time"]
    assert convert("2026-11-26 20:00:00") == "2026-11-27 04:00:00"
    assert form(admin, "/admin/books", mode="delete", id=1).status_code == 409
    assert post(admin, "/api/loans", reader_id=3, book_id=1).status_code == 409
    assert first.get("/api/me/loans?reader_id=3").json[0]["id"] == loan
    assert second.get("/api/me/loans?reader_id=2").json == []
    assert post(second, f"/api/loans/{loan}/close", actor_id=1).status_code == 403
    assert post(admin, "/api/loans", reader_id=2, book_id=1).status_code == 409
    assert post(admin, f"/api/loans/{loan}/renew").status_code == 200
    assert post(admin, f"/api/loans/{loan}/renew").status_code == 409
    assert form(admin, f"/api/loans/{loan}/close", status="returned").status_code == 302
    assert post(admin, f"/api/loans/{loan}/close").status_code == 409
    assert search() == [(1, 1)]
    result = post(admin, "/api/loans", reader_id=3, book_id=1)
    assert result.status_code == 201
    assert post(admin, f"/api/loans/{result.json['id']}/close", status="damaged").status_code == 200
    assert search() == [(1, 0)]
    assert form(first, "/logout").status_code == 302
    assert first.get("/api/me/loans").status_code == 401


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="Hugging Face 模型名称或本地模型目录")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="library-web-") as directory:
        cli = [sys.executable, str(Path(__file__).with_name("web.py"))]
        subprocess.run(cli + ["init", "--db", directory], check=True)
        subprocess.run(cli + ["init", "--db", directory], check=True)
        for user in (1, 2, 3):
            result = subprocess.run(
                cli + ["password", "--db", directory, "--user", str(user)],
                input="test-password\n", text=True, capture_output=True, start_new_session=True,
            )
            assert result.returncode == 0, result.stderr
        db.open(directory)
        try:
            run(args.model)
        finally:
            db.close()
    print("PASS: Web authentication, authorization, input, staff management, search and loan lifecycle")

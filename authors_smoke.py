"""Verify author management and its effect on book records."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import pylibseekdb as db

from search import fingerprint
from web import create_app


def run():
    app = create_app(db.connect, "test-only")
    app.testing = True

    def csrf(client):
        with client.session_transaction() as state:
            return state["csrf"]

    def form(client, path, **data):
        return client.post(path, data=dict(data, csrf=csrf(client)))

    admin = app.test_client()
    assert admin.get("/login").status_code == 200
    assert form(admin, "/login", username="admin", password="test-password").status_code == 302

    page = admin.get("/admin/authors")
    assert page.status_code == 200 and "作者管理" in page.text
    for name in ("实验作者甲", "张明远", "周立新"):
        assert name in page.text, name

    connection = db.connect()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT COUNT(*) FROM authors")
        assert cursor.fetchone()[0] == 8
        cursor.close()
    finally:
        connection.close()

    assert admin.post("/admin/authors", data=dict(id=9, name="无令牌")).status_code == 403
    assert form(admin, "/admin/authors", id=9, name="孙可").status_code == 302
    assert "孙可" in admin.get("/admin/authors").text
    assert form(admin, "/admin/authors", id=9, name="编号重复").status_code == 409
    assert form(admin, "/admin/authors", id=0, name="非法编号").status_code == 400
    assert form(admin, "/admin/authors", mode="edit", id=3, name="张明远（修订）").status_code == 302
    assert "张明远（修订）" in admin.get("/admin/authors").text
    assert form(admin, "/admin/authors", mode="edit", id=99, name="不存在").status_code == 404
    assert form(admin, "/admin/authors", mode="delete", id=1).status_code == 409

    # 用新作者录入图书，再改名，确认不影响库存与借阅字段
    assert form(admin, "/admin/books", id=30, title="并发程序设计", author_id=9, category_id=1,
                description="线程、锁与内存模型的实践。", total=3, visible=1).status_code == 302
    books = admin.get("/admin/books").text
    assert "并发程序设计" in books and "孙可" in books
    assert form(admin, "/admin/authors", mode="delete", id=9).status_code == 409
    assert form(admin, "/admin/authors", mode="edit", id=9, name="孙可（修订）").status_code == 302
    connection = db.connect()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT total,available FROM books WHERE id=30")
        assert cursor.fetchone() == (3, 3)
        cursor.execute("SELECT name FROM authors WHERE id=9")
        assert cursor.fetchone()[0] == "孙可（修订）"
        cursor.close()
    finally:
        connection.close()
    assert form(admin, "/admin/books", mode="delete", id=30).status_code == 302
    assert form(admin, "/admin/authors", mode="delete", id=9).status_code == 302
    assert "孙可" not in admin.get("/admin/authors").text

    reader = app.test_client()
    assert reader.get("/login").status_code == 200
    assert form(reader, "/login", username="reader_a", password="test-password").status_code == 302
    assert reader.get("/admin/authors").status_code == 403
    assert form(reader, "/admin/authors", id=10, name="越权").status_code == 403

    # 作者名参与语义编码的指纹
    assert fingerprint("书名", "张明远", "计算机", "简介") != fingerprint("书名", "张明远（修订）", "计算机", "简介")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="library-authors-") as directory:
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
            run()
        finally:
            db.close()
    print("PASS: author creation, rename, deletion guards, book linkage and auth")
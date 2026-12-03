"""Verify category management and its effect on book classification."""
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import pylibseekdb as db

from search import fingerprint, reconcile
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

    page = admin.get("/admin/categories")
    assert page.status_code == 200 and "分类管理" in page.text
    for name in ("计算机", "文学", "数学", "历史", "科普"):
        assert name in page.text, name

    connection = db.connect()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT COUNT(*) FROM categories")
        assert cursor.fetchone()[0] == 12
        cursor.close()
    finally:
        connection.close()

    assert admin.post("/admin/categories", data=dict(id=15, name="无令牌")).status_code == 403
    assert form(admin, "/admin/categories", id=13, name="地理").status_code == 302
    assert "地理" in admin.get("/admin/categories").text
    assert form(admin, "/admin/categories", id=14, name="地理").status_code == 409
    assert form(admin, "/admin/categories", id=13, name="地理二").status_code == 409
    assert form(admin, "/admin/categories", id=0, name="非法编号").status_code == 400
    assert form(admin, "/admin/categories", mode="edit", id=12, name="科学普及").status_code == 302
    assert "科学普及" in admin.get("/admin/categories").text
    assert form(admin, "/admin/categories", mode="edit", id=99, name="不存在").status_code == 404
    assert form(admin, "/admin/categories", mode="delete", id=1).status_code == 409
    assert form(admin, "/admin/categories", mode="delete", id=13).status_code == 302
    assert "地理" not in admin.get("/admin/categories").text

    # 新增图书时使用刚扩充的分类，并核对库存与总量
    assert form(admin, "/admin/books", id=20, title="集合论初步", author_id=1, category_id=3,
                description="从集合与映射讲到基数。", total=2, visible=1).status_code == 302
    books = admin.get("/admin/books").text
    assert "集合论初步" in books and "数学" in books
    assert form(admin, "/admin/books", mode="edit", id=20, title="集合论初步", author_id=1,
                category_id=3, description="从集合与映射讲到基数。", total=5,
                visible=1).status_code == 302
    connection = db.connect()
    try:
        cursor = connection.cursor()
        cursor.execute("SELECT total,available FROM books WHERE id=20")
        assert cursor.fetchone() == (5, 5)
        cursor.close()
    finally:
        connection.close()
    assert form(admin, "/admin/books", id=21, title="非法分类", author_id=1,
                category_id=99, total=1).status_code == 400

    # 分类改名后指纹变化，检索前的 reconcile 必须重编码一次
    def encoder(texts):
        return [[float(len(text) % 7 + 1)] * 512 for text in texts]

    connection = db.connect()
    try:
        before = reconcile(connection, encoder)
        assert before["added"] == 4 and before["updated"] == 0, before
        assert form(admin, "/admin/categories", mode="edit", id=3, name="数学与统计").status_code == 302
        after = reconcile(connection, encoder)
        assert after["added"] == 0 and after["updated"] == 1, after
    finally:
        connection.close()

    reader = app.test_client()
    assert reader.get("/login").status_code == 200
    assert form(reader, "/login", username="reader_a", password="test-password").status_code == 302
    assert reader.get("/admin/categories").status_code == 403
    assert form(reader, "/admin/categories", id=16, name="越权").status_code == 403

    # 分类名参与语义编码：改名后指纹必须变化，检索前的 reconcile 才会重编码
    assert fingerprint("书名", "作者", "科普", "简介") != fingerprint("书名", "作者", "科学普及", "简介")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="library-categories-") as directory:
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
    print("PASS: category creation, rename, deletion guards, book classification and auth")
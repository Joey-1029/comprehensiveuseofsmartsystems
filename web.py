"""Flask application for library staff and readers."""
import argparse
from datetime import datetime, timedelta, timezone
import hmac
from importlib import import_module
import os
import secrets
from pathlib import Path

from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from loans import MAX_EXTENSION_DAYS, renewal_limit, renew_for_self
from loans import LoanError, borrow, borrow_for_self, close_loan, renew, return_for_self


def query(sql):
    cursor = g.db.cursor()
    try:
        cursor.execute(sql)
        if sql.lstrip().upper().startswith(("SELECT ", "SHOW ")):
            return cursor.fetchall()
    finally:
        cursor.close()


def literal(value):
    # Hex encoding keeps user text out of SQL syntax while preserving Unicode.
    return "CONVERT(X'%s' USING utf8mb4)" % value.encode("utf-8").hex() if value else "''"


def number(value, minimum=1, maximum=2**63 - 1):
    if isinstance(value, str) and value.isascii() and value.isdecimal() and len(value) <= 19:
        value = int(value)
    if type(value) is not int or not minimum <= value <= maximum:
        abort(400, "无效的编号或数量")
    return value


def field(data, name, limit, required=True):
    value = data.get(name, "")
    if not isinstance(value, str):
        abort(400, "无效的文本")
    value = value.strip()
    if len(value) > limit or (required and not value) or "\0" in value:
        abort(400, f"字段 {name} 无效")
    return value


def password(data, required=True):
    value = data.get("password", "")
    if not isinstance(value, str) or ((value or required) and not 8 <= len(value) <= 128):
        abort(400, "密码须为 8 至 128 个字符")
    return value


BOOKS = """SELECT b.id,b.title,a.name,c.name,b.available,b.total,b.description,
                  b.visible,b.author_id,b.category_id
           FROM books b JOIN authors a ON a.id=b.author_id
           JOIN categories c ON c.id=b.category_id"""


def create_app(connect, secret_key, semantic_search=None):
    app = Flask(__name__)
    app.config.update(SECRET_KEY=secret_key, SESSION_COOKIE_SAMESITE="Lax",
                      SESSION_COOKIE_SECURE=os.environ.get("LIBRARY_SECURE_COOKIE") == "1",
                      MAX_CONTENT_LENGTH=32768)

    @app.template_filter("beijing_time")
    def beijing_time(value):
        if value is None:
            return "—"
        if isinstance(value, str):
            value = datetime.fromisoformat(value)
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone(timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")

    @app.after_request
    def prevent_private_cache(response):
        # 个人记录和管理页不能直接使用旧的 HTTP 缓存，访问时需要重新经过服务器。
        if request.endpoint != "static":
            response.headers["Cache-Control"] = "private, no-store"
        return response

    def direct_navigation():
        # 地址栏粘贴、书签、外站跳入均视为新入口。使用浏览器提供的请求来源，
        # 而不是试图读取剪贴板。来源判断只影响导航，权限仍由账号和角色决定。
        site = request.headers.get("Sec-Fetch-Site")
        if site is not None:
            return site != "same-origin"
        # 旧浏览器可能没有 Fetch Metadata，用完整站点前缀比较（包含端口和末尾斜线）。
        # 普通 API 客户端仍按原有的会话认证和 401/403 规则处理。
        if request.path.startswith("/api/") and "text/html" not in request.accept_mimetypes:
            return False
        return not (request.referrer or "").startswith(request.host_url)

    @app.before_request
    def load_session():
        # 直接打开受保护链接时，即使浏览器已有登录 Cookie，也先显示登录表单。
        # 不主动注销其他标签页。站内菜单、查询表单和登录后的跳转仍正常工作。
        if (request.method == "GET" and request.endpoint not in ("login", "register", "static")
                and direct_navigation()):
            return redirect(url_for("login"))
        g.db = connect()
        g.user = None
        if "user_id" in session:
            rows = query(f"SELECT id,username,role FROM users WHERE active=TRUE AND id={number(session['user_id'])}")
            if rows:
                g.user = rows[0]
            else:
                session.clear()
        if "csrf" not in session:
            session["csrf"] = secrets.token_urlsafe(32)
        if request.method == "POST":
            token = request.headers.get("X-CSRF-Token") or request.form.get("csrf", "")
            if not hmac.compare_digest(token.encode(), session["csrf"].encode()):
                abort(403, "请求校验失败")
        if request.endpoint not in ("login", "register", "static") and not g.user:
            if request.path.startswith("/api/"):
                abort(401, "请先登录")
            return redirect(url_for("login"))

    @app.teardown_request
    def close_db(error):
        connection = g.pop("db", None)
        if connection is not None:
            connection.close()

    @app.errorhandler(LoanError)
    def denied(error):
        return failure(409, str(error))

    def failure(status, message):
        if request.path.startswith("/api/") and request.is_json:
            return jsonify(error=message), status
        return render_template("library.html", page="error", message=message), status

    from werkzeug.exceptions import HTTPException

    @app.errorhandler(HTTPException)
    def http_error(error):
        if request.path.startswith("/api/") and (request.method == "GET" or request.is_json):
            return jsonify(error=error.description), error.code
        return failure(error.code, error.description)

    def admin():
        if g.user[2] != "admin":
            abort(403, "需要管理员权限")

    def payload():
        data = request.get_json() if request.is_json else request.form
        if not hasattr(data, "get"):
            abort(400, "请求须为对象")
        return data

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            username = field(request.form, "username", 80)
            supplied = request.form.get("password", "")
            if len(supplied) > 128:
                abort(400, "密码过长")
            rows = query("SELECT u.id,p.password_hash FROM users u JOIN web_credentials p "
                         f"ON p.user_id=u.id WHERE u.active=TRUE AND u.username={literal(username)}")
            if rows and check_password_hash(rows[0][1], supplied):
                session.clear()
                session["user_id"] = int(rows[0][0])
                return redirect("/catalog")
            return render_template("library.html", page="login", message="用户名或密码错误"), 401
        return render_template("library.html", page="login")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        # 注册表单只收用户名和密码，角色、编号和启用状态全部由服务器决定。
        if request.method == "GET":
            return render_template("library.html", page="register")
        name = request.form.get("username", "").strip()
        secret = request.form.get("password", "")

        def reject(message, status=400):
            return render_template("library.html", page="register", username=name, message=message), status

        if not name or len(name) > 80 or not name.isprintable():
            return reject("请输入 1 至 80 个可显示字符作为用户名")
        if not 8 <= len(secret) <= 128:
            return reject("密码须为 8 至 128 个字符")
        if secret != request.form.get("confirm"):
            return reject("两次输入的密码不一致")
        username = literal(name)
        g.db.rollback()
        query("START TRANSACTION")
        try:
            if query(f"SELECT id FROM users WHERE username={username}"):
                g.db.rollback()
                return reject("用户名已被使用，请换一个用户名", 409)
            # 原库的 users.id 不是自增列。使用八位编号，保留管理员手工编号和旧账号。
            reader_id = 10000000 + secrets.randbelow(90000000)
            while query(f"SELECT id FROM users WHERE id={reader_id}"):
                reader_id = 10000000 + secrets.randbelow(90000000)
            query("INSERT INTO users (id,username,role,active) "
                  f"VALUES ({reader_id},{username},'reader',TRUE)")
            store_password(reader_id, secret)
            g.db.commit()
        except Exception:
            # 并发同名注册由用户名唯一约束兜底，凭据写入失败也不会留下半个账号。
            g.db.rollback()
            if query(f"SELECT id FROM users WHERE username={username}"):
                return reject("用户名已被使用，请换一个用户名", 409)
            raise
        flash("注册成功，请使用新账号登录。")
        return redirect(url_for("login"))

    @app.post("/logout")
    def logout():
        session.clear()
        return redirect(url_for("login"))

    def catalog_rows(term, category, available, ids=None, title="", author=""):
        conditions = ["b.visible=TRUE"]
        if category:
            conditions.append(f"b.category_id={number(category)}")
        if available:
            conditions.append("b.available>0")
        if title:
            conditions.append(f"INSTR(b.title,{literal(title)})>0")
        if author:
            conditions.append(f"INSTR(a.name,{literal(author)})>0")
        if term:
            value = literal(term)
            conditions.append(f"(INSTR(b.title,{value})>0 OR INSTR(a.name,{value})>0 "
                              f"OR INSTR(b.description,{value})>0)")
        if ids is not None:
            if not ids:
                return []
            conditions.append("b.id IN (" + ",".join(str(item) for item in ids) + ")")
        rows = query(BOOKS + " WHERE " + " AND ".join(conditions) + " ORDER BY b.id")
        if ids is not None:
            rank = {item: index for index, item in enumerate(ids)}
            rows = sorted(rows, key=lambda row: rank[row[0]])
        return rows

    @app.get("/")
    def entry():
        # 分享站点根地址时固定打开登录页。兼容旧版带筛选条件的目录链接。
        if request.args:
            return catalog()
        return redirect(url_for("login"))

    @app.get("/catalog", endpoint="catalog_page")
    @app.get("/search")
    @app.get("/api/books/search")
    def catalog():
        term = field(request.args, "q", 200, False)
        category = request.args.get("category", "")
        available = request.args.get("available") == "1"
        search = request.path not in ("/", "/catalog")
        ids = None
        title = field(request.args, "title", 200, False)
        author = field(request.args, "author", 120, False)
        search_warning = None
        if semantic_search and search and term and request.args.get("mode") != "keyword":
            from search import SearchError

            candidates = catalog_rows("", category, available, title=title, author=author)
            try:
                ids = list(dict.fromkeys(number(item) for item in semantic_search(
                    g.db, term, candidate_ids=[row[0] for row in candidates],
                )))
            except SearchError:
                app.logger.exception("Semantic search unavailable")
                g.db.rollback()
                search_warning = "语义搜索暂不可用，已显示关键词搜索结果。"
        rows = catalog_rows("" if ids is not None else term, category, available, ids, title, author)
        if request.path.startswith("/api/"):
            response = jsonify([dict(id=row[0], title=row[1], category=row[3], available=row[4])
                                for row in rows])
            if search_warning:
                response.headers["X-Library-Search-Mode"] = "keyword-fallback"
            return response
        return render_template("library.html", page="search" if search else "catalog",
                               books=rows, categories=query("SELECT id,name FROM categories ORDER BY id"),
                               semantic=bool(semantic_search), search_warning=search_warning)

    def loan_rows(where=""):
        return query("SELECT l.id,b.title,u.username,l.borrowed_at,l.due_at,l.status,l.renewals,l.closed_at "
                     "FROM loans l JOIN books b ON b.id=l.book_id JOIN users u ON u.id=l.reader_id "
                     + where + " ORDER BY l.id DESC")

    @app.get("/me/loans")
    @app.get("/api/me/loans")
    def my_loans():
        rows = loan_rows(f"WHERE l.reader_id={number(g.user[0])}")
        if request.path.startswith("/api/"):
            keys = ("id", "title", "reader", "borrowed_at", "due_at", "status", "renewals", "closed_at")
            return jsonify([dict(zip(keys, row)) for row in rows])
        limits = {row[0]: renewal_limit(row[4], row[6]) for row in rows if row[5] == "open"}
        return render_template("library.html", page="mine", records=rows,
                               limits=limits, max_days=MAX_EXTENSION_DAYS)

    @app.get("/admin/loans")
    def lending():
        admin()
        return render_template("library.html", page="lending", records=loan_rows(),
                               readers=query("SELECT id,username FROM users WHERE role='reader' AND active=TRUE ORDER BY id"),
                               books=catalog_rows("", "", True),
                               stats=query("SELECT b.title,COUNT(l.id),SUM(CASE WHEN "
                                           "l.status='open' AND l.due_at<UTC_TIMESTAMP() THEN 1 ELSE 0 END) "
                                           "FROM books b LEFT JOIN loans l ON l.book_id=b.id "
                                           "GROUP BY b.id,b.title ORDER BY COUNT(l.id) DESC,b.id"))

    @app.post("/me/loans")
    def self_borrow():
        # 读者自助只能提交书号。管理员代借仍由原 /api/loans 接口办理。
        if g.user[2] != "reader":
            abort(403, "仅限读者本人借阅")
        data = payload()
        if "reader_id" in data or "actor_id" in data:
            abort(403, "自助借阅不能指定其他用户")
        book_id = number(data.get("book_id"))
        g.db.rollback()
        borrow_for_self(g.db, int(g.user[0]), book_id)
        flash("借阅成功，请在下方查看应还日期。")
        return redirect("/me/loans")

    @app.post("/me/loans/<int:loan_id>/renew")
    def self_renew(loan_id):
        # 只接收延期天数，借阅归属和原到期日均从数据库读取。
        data = payload()
        if g.user[2] != "reader" or any(key in data for key in ("reader_id", "actor_id", "due_at")):
            abort(403, "只能为本人借阅的图书申请延期")
        days = number(data.get("days"), 1, MAX_EXTENSION_DAYS)
        g.db.rollback()
        due = renew_for_self(g.db, int(g.user[0]), number(loan_id), days)
        flash(f"已延期 {days} 天，请于北京时间 {beijing_time(due)} 前归还。")
        return redirect("/me/loans")

    @app.post("/me/loans/<int:loan_id>/return")
    def self_return(loan_id):
        # 只接受当前会话的读者身份。网址中的流水号还需在事务中核对归属和状态。
        if g.user[2] != "reader" or any(key in payload() for key in ("reader_id", "actor_id", "status")):
            abort(403, "只能归还本人借阅的图书")
        g.db.rollback()
        return_for_self(g.db, int(g.user[0]), number(loan_id))
        flash("还书成功，图书已归还，库存已更新。")
        return redirect("/me/loans")

    @app.post("/api/loans")
    def borrow_book():
        admin()
        data = payload()
        g.db.rollback()
        loan_id = borrow(g.db, int(g.user[0]), number(data.get("reader_id")), number(data.get("book_id")))
        return (jsonify(id=loan_id), 201) if request.is_json else redirect(url_for("lending"))

    @app.post("/api/loans/<int:loan_id>/close")
    @app.post("/api/loans/<int:loan_id>/renew")
    def change_loan(loan_id):
        admin()
        data = payload()
        g.db.rollback()
        if request.path.endswith("/renew"):
            result = dict(due_at=renew(g.db, int(g.user[0]), number(loan_id)).isoformat())
        else:
            close_loan(g.db, int(g.user[0]), number(loan_id), data.get("status", "returned"))
            result = dict(id=loan_id)
        return jsonify(result) if request.is_json else redirect(url_for("lending"))

    @app.route("/admin/books", methods=["GET", "POST"])
    def books_admin():
        admin()
        if request.method == "POST":
            data = request.form
            book_id = number(data.get("id"))
            if data.get("mode") == "delete":
                query("START TRANSACTION")
                if not query(f"SELECT id FROM books WHERE id={book_id} FOR UPDATE"):
                    abort(404, "图书不存在")
                if query(f"SELECT id FROM loans WHERE book_id={book_id} LIMIT 1"):
                    abort(409, "有借阅历史的图书可以下架")
                query(f"DELETE FROM books WHERE id={book_id}")
                g.db.commit()
                return redirect(url_for("books_admin"))
            title = literal(field(data, "title", 200))
            description = literal(field(data, "description", 5000, False))
            author = number(data.get("author_id"))
            category = number(data.get("category_id"))
            total = number(data.get("total"), 0, 2**31 - 1)
            visible = int(data.get("visible") == "1")
            if not query(f"SELECT id FROM authors WHERE id={author}") or not query(f"SELECT id FROM categories WHERE id={category}"):
                abort(400, "作者或分类不存在")
            query("START TRANSACTION")
            current = query(f"SELECT total,available FROM books WHERE id={book_id} FOR UPDATE")
            if data.get("mode") == "edit":
                if not current:
                    abort(404, "图书不存在")
                old_total, old_available = current[0]
                available = total - (old_total - old_available)
                if available < 0:
                    abort(409, "总馆藏不能少于当前借出数量")
                query(f"UPDATE books SET title={title},description={description},author_id={author},"
                      f"category_id={category},total={total},available={available},visible={visible} WHERE id={book_id}")
            else:
                if current:
                    abort(409, "图书编号已存在")
                query("INSERT INTO books (id,title,author_id,category_id,description,total,available,visible) "
                      f"VALUES ({book_id},{title},{author},{category},{description},{total},{total},{visible})")
            g.db.commit()
            return redirect(url_for("books_admin"))
        return render_template("library.html", page="books", books=query(BOOKS + " ORDER BY b.id"),
                               authors=query("SELECT id,name FROM authors ORDER BY id"),
                               categories=query("SELECT id,name FROM categories ORDER BY id"))

    @app.route("/admin/readers", methods=["GET", "POST"])
    def readers_admin():
        admin()
        if request.method == "POST":
            data = request.form
            reader_id = number(data.get("id"))
            editing = data.get("mode") == "edit"
            username = literal(field(data, "username", 80))
            new_password = password(data, not editing)
            active = int(data.get("active") == "1")
            query("START TRANSACTION")
            current = query(f"SELECT role FROM users WHERE id={reader_id} FOR UPDATE")
            if editing and (not current or current[0][0] != "reader"):
                abort(404, "读者不存在")
            if not editing and current:
                abort(409, "用户编号已存在")
            if query(f"SELECT id FROM users WHERE username={username} AND id<>{reader_id}"):
                abort(409, "用户名已存在")
            if editing:
                query(f"UPDATE users SET username={username},active={active} WHERE id={reader_id} AND role='reader'")
            else:
                query(f"INSERT INTO users (id,username,role,active) VALUES ({reader_id},{username},'reader',{active})")
            if new_password:
                store_password(reader_id, new_password)
            g.db.commit()
            return redirect(url_for("readers_admin"))
        return render_template("library.html", page="readers",
                               readers=query("SELECT id,username,active FROM users WHERE role='reader' ORDER BY id"))

    return app


def store_password(user_id, value):
    query(f"DELETE FROM web_credentials WHERE user_id={user_id}")
    query(f"INSERT INTO web_credentials (user_id,password_hash) VALUES ({user_id},{literal(generate_password_hash(value))})")


def main():
    import getpass
    import pylibseekdb as db

    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("init", "password", "serve"))
    parser.add_argument("--db", default=".library-db")
    parser.add_argument("--user", type=int)
    parser.add_argument("--port", type=int, default=5000)
    args = parser.parse_args()
    if args.action == "password" and args.user is None:
        parser.error("password requires --user")
    secret = os.environ.get("LIBRARY_SECRET_KEY", "")
    if args.action == "serve" and len(secret) < 32:
        parser.error("Set LIBRARY_SECRET_KEY to a random secret of at least 32 characters")
    search_module = os.environ.get("LIBRARY_SEARCH_MODULE") if args.action == "serve" else None
    semantic_search = import_module(search_module).semantic_search if search_module else None
    db.open(str(Path(args.db).resolve()))
    app = create_app(db.connect, secret, semantic_search)
    try:
        if args.action == "serve":
            app.run(port=args.port)
            return
        with app.app_context():
            g.db = db.connect()
            try:
                if args.action == "init":
                    if not query("SHOW TABLES LIKE 'users'"):
                        for name in ("schema.sql", "seed.sql"):
                            script = Path(__file__).with_name(name).read_text(encoding="utf-8")
                            for statement in script.split(";"):
                                if statement.strip():
                                    query(statement)
                    query("CREATE TABLE IF NOT EXISTS web_credentials (user_id BIGINT PRIMARY KEY "
                          "REFERENCES users(id), password_hash VARCHAR(255) NOT NULL)")
                else:
                    user_id = number(args.user)
                    if not query(f"SELECT id FROM users WHERE id={user_id}"):
                        parser.error("Unknown user")
                    value = getpass.getpass("Password: ")
                    if not 8 <= len(value) <= 128:
                        parser.error("Password must be 8 to 128 characters")
                    store_password(user_id, value)
                g.db.commit()
            finally:
                g.db.close()
    finally:
        db.close()


if __name__ == "__main__":
    main()

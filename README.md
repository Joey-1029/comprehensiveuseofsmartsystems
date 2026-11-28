# 基于 SeekDB 的智能图书馆管理系统

数据库实验三。当前仓库提供组长负责的关系数据库和借阅服务。Web 登录、图书管理界面与中文语义搜索由对应成员接入。

## 本地验证

用 Ubuntu 下的 Python 3.12 创建虚拟环境，安装 `requirements.txt`，然后运行 `python smoke.py`。也可以用此前已安装相同版本的虚拟环境。测试数据库写入临时目录，使用模拟用户，运行过程无需下载中文向量模型。

应用初始化时用 UTF-8 依次执行 `schema.sql` 和 `seed.sql`。种子数据用于开发和展示，只在空库执行一次。样例用户 ID 1 为管理员，2 和 3 为读者，图书 ID 1 只有一册。用户种子行只定义身份与角色。登录接入时由队友 A 增加凭据存储与开发账号初始化。

## 关系设计

```mermaid
erDiagram
    AUTHORS ||--o{ BOOKS : writes
    CATEGORIES ||--o{ BOOKS : classifies
    BOOKS ||--o{ LOANS : records
    USERS ||--o{ LOANS : borrows
```

首版每本书关联一位作者和一个分类。图书库存满足可借量介于 0 和总量之间。借阅结束保留历史记录，丢失和损坏结案会扣减馆藏总量。读者状态与到期时间复合索引用于查询未结案及逾期记录，图书分类索引用于公开目录筛选，借阅图书索引用于关联与统计。示例 JOIN 和聚合在 `queries.sql`。

## 给 Web 和搜索模块的约定

- 使用数据库表中的整数用户 ID 与图书 ID。登录后的调用者 ID 由服务端会话提供，禁止从请求体读取。
- 借阅操作调用 `borrow(conn, actor_id, reader_id, book_id)` 返回借阅 ID，`close_loan(conn, actor_id, loan_id, status="returned")` 结案，`renew(conn, actor_id, loan_id)` 返回新的 UTC 到期时间。每次使用该服务时传入无未提交工作的连接。业务拒绝抛出 `LoanError`。读者历史查询必须以当前会话身份限制记录归属。
- 首版规则为每人最多五本，借期 30 天，可在逾期前续借一次并延长 14 天。有逾期记录时暂停新借。规则可由小组在联调前调整。
- 建议的 HTTP 路由为 `POST /api/loans`、`POST /api/loans/{id}/close`、`POST /api/loans/{id}/renew`、`GET /api/me/loans` 和 `GET /api/books/search?q=...`。语义检索以 `books.id` 关联，返回 ID、书名、分类及实时 `available`，仅返回当前公开图书。向量字段或独立向量表由搜索模块接入时确定。
- 联调顺序为搜到单册书、借出、搜索显示无库存、第二位读者借阅被拒绝、还书后恢复可借、切换账号核对借阅记录隔离。

## 中文语义检索

`search.py` 提供 `semantic_search(connection, query)`，返回按相似度排序的图书 ID；Web 层再用实时业务表过滤可见性、分类和库存。首次使用先建向量表并全量编码：

```bash
pip install -r requirements-search.txt
pip install torch --index-url https://download.pytorch.org/whl/cpu
python search_index.py init    --db .library-db
python search_index.py rebuild --db .library-db
LIBRARY_SEARCH_MODULE=search LIBRARY_SECRET_KEY=... python web.py serve --db .library-db
```

图书增删改由检索前的内容指纹校对自动同步，无需重启；模型、阈值、测试结果和性能见 `docs/semantic-search.md`。

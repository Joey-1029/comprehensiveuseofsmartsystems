# 基于 SeekDB 的智能图书馆管理系统

数据库实验三。当前仓库提供组长负责的关系数据库和借阅服务。Web 登录、图书管理界面与中文语义搜索由对应成员接入。

## 本地验证

用 Ubuntu 下的 Python 3.12 创建虚拟环境，安装 `requirements.txt`，然后运行 `python smoke.py`。也可以用此前已安装相同版本的虚拟环境。测试数据库写入临时目录，使用模拟用户，运行过程无需下载中文向量模型。

应用初始化时用 UTF-8 依次执行 `schema.sql` 和 `seed.sql`。种子数据用于开发和展示，只在空库执行一次。样例用户 ID 1 为管理员，2 和 3 为读者，图书 ID 1 只有一册；样例分类为 1 计算机、2 文学，另有数学、物理、化学、生物、历史、哲学、经济管理、艺术、外语、科普共 12 个分类可用于新增图书；样例作者为 1 实验作者甲、2 实验作者乙，另有 6 位作者可用于新增图书。用户种子行只定义身份与角色。登录接入时由队友 A 增加凭据存储与开发账号初始化。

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

## Web 与权限

在 Ubuntu / WSL 的 Python 3.12 环境运行以下命令。初始化使用现有 SQL
脚本创建示例库，已有业务表的数据库仅添加 Web 凭据表。

```bash
python3 -m venv ~/.venvs/smart-library
source ~/.venvs/smart-library/bin/activate
pip install -r requirements.txt
DEMO_DB="$(mktemp -d "$HOME/smart-library-demo.XXXXXX")"
printf '演示数据库 %s\n' "$DEMO_DB"
python web.py init --db "$DEMO_DB" &&
python web.py password --db "$DEMO_DB" --user 1 &&
python web.py password --db "$DEMO_DB" --user 2 &&
python web.py password --db "$DEMO_DB" --user 3 &&
export LIBRARY_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex())')" &&
python web.py serve --db "$DEMO_DB"
```

打开 http://127.0.0.1:5000/，用刚设置的密码登录 admin、reader_a 或
reader_b。三个密码依次设置，每个至少 8 个字符。虚拟环境和数据库都放在 WSL 的 Linux 文件系统，代码可保留在 /mnt/d。重启时沿用输出的数据库路径可保留账号与数据，每次重新创建临时目录可从空白样例重新演示。页面借阅时间显示为北京时间。密码以 Werkzeug 哈希保存。通过 HTTPS 部署时设置
`LIBRARY_SECURE_COOKIE=1`。各命令可通过 `--db` 指定同一个数据库目录。

管理员可录入、编辑、删除无借阅历史的图书或下架图书，维护图书分类（新增、改名、删除未使用的分类），
创建、修改、停用读者账号，并办理借出、
归还、续借、丢失或损坏结案，并查看累计借阅与逾期统计。管理页保留已有借阅记录所引用的身份与图书。读者只能浏览公开图书
和查看自己的借阅记录。账户身份由会话确定，写请求需要 CSRF 令牌。
JSON 写接口使用同一登录会话，并在 `X-CSRF-Token` 头传入页面表单中的令牌。

图书分类在「分类管理」页维护：可新增、改名，只有未被任何图书使用的分类才能删除，删除时若有图书引用会返回 409。作者在「作者管理」页用同样的规则维护，作者编号唯一，名下有图书时不能删除；作者表不限制重名，同名作者视为不同人。

已有数据库不会因 `seed.sql` 变更而自动补分类和作者，可重复执行下面两条命令补齐，也可在页面逐个新增：

```bash
python seed_categories.py --db ~/library-web-db
python seed_authors.py --db ~/library-web-db
```

分类名和作者名都参与语义编码的指纹，改名后下一次检索会由 `reconcile` 自动重编码，不需要重建索引。

搜索页默认按书名、作者和简介匹配关键词。B 接入时在应用装配中向
`create_app(connect, secret_key, semantic_search=...)` 传入
`semantic_search(connection, term)`，函数返回按相关度排列的整数图书 ID。
启动时也可通过 LIBRARY_SEARCH_MODULE 指定导出该函数的 Python 模块。Web 层按照返回顺序读取公开图书和实时库存，并应用分类、可借筛选。
向量初始化和变更同步由语义搜索模块接入后共同验证。

运行 `python web_smoke.py` 可在独立 SeekDB 临时库验证登录、角色校验、
跨读者访问、非法输入、CSRF、管理操作和借还库存恢复。`python categories_smoke.py`
另外覆盖分类的新增、改名、删除保护，以及图书引用新分类后的库存与语义重编码；
`python authors_smoke.py` 覆盖作者的新增、改名、删除保护和图书作者字段。
测试中的检索函数
模拟 B 返回命中 ID，真实语义检索需等模型及索引接入后联调。


### 现场演示顺序

1. 管理员先打开两个借阅办理页，再在其中一页为 reader_a 借出编号 1 的《数据库事务入门》。
2. 用读者账号搜索这本书，确认图书仍然可见，状态显示不可借。
3. 在先前打开的另一个借阅办理页为 reader_b 提交同一本书的借阅请求，核对库存不足提示。
4. 分别登录两位读者查看「我的借阅」，核对只有 reader_a 看到这笔记录。
5. 管理员归还该书，读者重新查询应显示可借 1 册，reader_a 的记录显示已归还。
6. 管理员打开借阅统计，核对累计借阅次数以及当前逾期数量。

借阅服务在同一事务更新库存和借阅记录。Web 页面每次查询都读取当前库存，
因此同一本书借出后仍可被搜索到，归还后可借量随数据库更新。


### 本机验证结果

在 Ubuntu WSL 的 Python 3.12 环境，`python web_smoke.py` 和
`python smoke.py` 均通过。Web 测试覆盖错误密码、未登录访问、CSRF、
伪造操作者、跨读者查询、非法编号、库存不足、续借、还书和损坏结案。
数据库回归覆盖最后一册的并发借阅。当前电脑可直接激活已安装的环境
`source ~/.venvs/smart-library/bin/activate`。

## 语义检索（已接入）

`search.py` 提供 `semantic_search(connection, term)`，返回按余弦相似度排序的整数图书 ID。实现要点：

- 编码文本为「书名。作者名。分类名。简介」，标题放最前，避免 512 截断时丢书名；`fingerprint` 用 `\x1f` 连接四段后取 SHA-256。
- 模型 `BAAI/bge-small-zh-v1.5`，取 `last_hidden_state[:, 0]`（CLS）再 L2 归一化，512 维。
- 向量表 `book_vectors(book_id, fingerprint, embedding VECTOR(512), updated_at)`，`CREATE VECTOR INDEX ... WITH (DISTANCE=cosine, TYPE=hnsw, LIB=vsag)`；近似查询为空时退回不带 `APPROXIMATE` 的精确扫描。
- 检索前 `reconcile` 按指纹增量同步：新增/改书名、作者、分类、简介自动重编码，删书删向量行；失败整体回滚。
- 默认阈值 `1.0 - distance >= 0.45`（`LIBRARY_SEARCH_MIN_SCORE` 可调），`limit=10`，候选数 `max(limit*3, 20)`。
- 向量只负责语义距离；可见性、分类、可借量由 Web 层读 `books` 表的实时值，所以借出后仍能搜到但显示「不可借」，还书后立即恢复。

启动语义检索需要两个环境变量和本地模型：

```bash
pip install -r requirements-search.txt
export LIBRARY_SEARCH_MODULE=search
export LIBRARY_SEARCH_MODEL=$HOME/models/bge-small-zh-v1.5
python web.py serve --db ~/library-web-db
```

索引维护命令（`--db` 指向同一个库目录）：

```bash
python search_index.py status --db ~/library-web-db   # 查看 stale/pending
python search_index.py sync   --db ~/library-web-db   # 增量同步
python search_index.py rebuild --db ~/library-web-db  # 全量重建
```

`python search_smoke.py` 覆盖编码、指纹、建表建索引、增量同步与阈值过滤。
不设置 `LIBRARY_SEARCH_MODULE` 时页面退回关键词检索，其他功能不受影响。

## 一键启动（Windows + WSL）

`run/` 目录存放本机用的启动入口，见 `run/README.md`：

- `run/serve-library.sh`：在 WSL 内启动服务，路径由脚本自身位置推导，可用 `LIBRARY_VENV`、`LIBRARY_DB`、`LIBRARY_SEARCH_MODEL`、`LIBRARY_PORT` 覆盖。
- `run/启动图书馆.cmd` / `run/停止图书馆.cmd`：双击入口，使用前改顶部 `DIST`（WSL 发行版名）与 `REPO_WSL`（本仓库在 WSL 中的路径）。

两点约束：数据库必须放在 WSL 的 Linux 文件系统上（SeekDB 在 `/mnt/<drive>` 上开库会报 `seekdb_open code=-1`）；服务必须由 `wsl.exe` 进程持有，不能 `nohup ... &` 后断开会话，否则 WSL 空闲关机会连端口转发一起消失。

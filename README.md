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
- 首版规则为每人最多五本，借期 30 天，可在逾期前续借一次，最多延长 14 天。有逾期记录时暂停新借。规则可由小组在联调前调整。
- 建议的 HTTP 路由为 `POST /api/loans`、`POST /api/loans/{id}/close`、`POST /api/loans/{id}/renew`、`GET /api/me/loans` 和 `GET /api/books/search?q=...`。语义检索以 `books.id` 关联，返回 ID、书名、分类及实时 `available`，仅返回当前公开图书。向量字段或独立向量表由搜索模块接入时确定。
- 联调顺序为搜到单册书、借出、搜索显示无库存、第二位读者借阅被拒绝、还书后恢复可借、切换账号核对借阅记录隔离。

## 安装和启动

在 Ubuntu 或 WSL2 的 Python 3.12 环境中，从解压后的代码目录执行。创建新的虚拟环境并安装 CPU 版模型依赖。

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements-search.txt
python -m pip install torch --index-url https://download.pytorch.org/whl/cpu
```

默认模型为 `BAAI/bge-small-zh-v1.5`，首次构建索引需要访问模型源。已有模型文件时，在下面启动流程之前执行 `export LIBRARY_SEARCH_MODEL=/你的模型目录`。模型与缓存存放在运行环境。

初始化、设置账号、构建向量和启动服务统一使用同一个 `DEMO_DB`。三个密码依次对应 `admin`、`reader_a` 和 `reader_b`，每个至少 8 个字符。重启时复用打印出来的数据库路径。

```bash
DEMO_DB="$(mktemp -d "$HOME/smart-library-demo.XXXXXX")"
printf '演示数据库 %s\n' "$DEMO_DB"
python web.py init --db "$DEMO_DB" &&
python web.py password --db "$DEMO_DB" --user 1 &&
python web.py password --db "$DEMO_DB" --user 2 &&
python web.py password --db "$DEMO_DB" --user 3 &&
python search_index.py rebuild --db "$DEMO_DB" &&
export LIBRARY_SECRET_KEY="$(python -c 'import secrets; print(secrets.token_hex(32))')" &&
LIBRARY_SEARCH_MODULE=search python web.py serve --db "$DEMO_DB"
```

打开 http://127.0.0.1:5000/ 登录。进入「找书」，可以搜索「想借一本讲并发控制和事务回滚的书」。用 Ctrl+C 停止应用。若只需关键词搜索，可跳过模型、索引重建和 `LIBRARY_SEARCH_MODULE=search`，依赖只需 `requirements.txt`。

管理员可维护图书和读者、办理借阅并查看统计。读者可浏览公开图书和自己的借阅。

### 读者自助服务

1. 在登录页选择「注册读者账号」，设置用户名和 8 至 128 位密码。注册只创建普通读者，系统分配八位编号，无需修改现有数据库表。
2. 登录后，在「图书目录」或「找书」点击「立即借阅」。系统根据当前登录身份登记借阅，成功后打开「我的借阅」。
3. 在「我的借阅」选择延期 1 至 14 天并确认。新到期日从原应还日计算，管理员和读者共享一次续借机会，已逾期或已结案的记录不能续借。
4. 点击「还书」后记录变为已归还，可借库存恢复。读者只能操作本人记录，丢失和损坏仍由管理员办理。

直接在地址栏粘贴受保护的页面链接会跳转登录页，站内菜单正常访问。服务器通过浏览器请求来源判断导航方式，这不会注销其他标签页。共用电脑时请点击「退出」。权限仍以会话和服务端校验为准。

密码以 Werkzeug 哈希保存，写请求校验 CSRF，JSON 写接口在 `X-CSRF-Token` 头传入令牌。通过 HTTPS 部署时设置 `LIBRARY_SECURE_COOKIE=1`。

图书增删改后的向量在搜索前同步。Web 先筛选候选图书，再按向量相似度排序，读取实时库存。详细配置见 [语义检索说明](docs/semantic-search.md)。

### 现场演示顺序

新建演示库预置 5 个分类、12 本图书。可在「找书」中保持查询不变，切换「计算机」和「文学」观察筛选结果。已有演示库会保留原数据，可用新的数据库目录加载扩充后的样例。

1. 管理员先打开两个借阅办理页，再在其中一页为 reader_a 借出编号 1 的《数据库事务入门》。
2. 用读者账号搜索这本书，确认图书仍然可见，状态显示不可借。
3. 在先前打开的另一个借阅办理页为 reader_b 提交同一本书的借阅请求，核对库存不足提示。
4. 分别登录两位读者查看「我的借阅」，核对只有 reader_a 看到这笔记录。
5. 管理员归还该书，读者重新查询应显示可借 1 册，reader_a 的记录显示已归还。
6. 管理员打开借阅统计，核对累计借阅次数以及当前逾期数量。

借阅服务在同一事务更新库存和借阅记录。Web 页面每次查询都读取当前库存，
因此同一本书借出后仍可被搜索到，归还后可借量随数据库更新。


### 验收查表

激活项目虚拟环境后，在代码目录运行以下命令。默认使用临时库执行 schema.sql 和 seed.sql，打印 SHOW TABLES 的结果和五张业务表的记录。初始化时有 2 位作者、12 本书、5 个分类、3 个用户，借阅表为空。

```bash
python inspect_tables.py
python inspect_tables.py --table books
python inspect_tables.py --table books --id 1
```

演示网页借还后，可先停止 Web 服务，再传入启动服务时使用的同一个数据库目录，检查实际保存的记录。

```bash
python inspect_tables.py --db "$DEMO_DB" --table books --id 1
python inspect_tables.py --db "$DEMO_DB" --table loans
```

### 自动化测试命令

依次运行 `python smoke.py`、`python search_smoke.py` 和 `python web_smoke.py`，覆盖数据库事务、并发借阅、向量同步、Web 权限与借还流程。使用真实模型时，将后两个命令分别加上 `--model BAAI/bge-small-zh-v1.5`，也可以传入本地模型目录。各测试使用独立临时数据库。

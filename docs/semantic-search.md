# 中文语义检索模块说明（组员 B）

本模块把书名、作者、分类和简介编码成 512 维向量，存进 SeekDB 的 HNSW 索引，按自然语言查询召回图书 ID。图书业务数据仍由组长维护的表提供，检索不复制库存，也不直接返回可借状态，避免缓存与事务不一致。

## 1. 分工边界

- 输入：`semantic_search(connection, query)`，`query` 为中文自然语言，长度上限由 Web 层限制为 200 字。
- 输出：按余弦相似度降序的 `int` 图书 ID 列表，最多 10 条（可配置）。
- 不做：可见性、分类、可借量过滤。这些条件由 `web.py` 的 `catalog_rows` 在实时 `books` 表上追加，因此借出后立刻显示不可借。
- 向量表以 `books.id` 关联，不复制书名和库存；图书被删除时同步删除向量。

## 2. 向量表与索引

```sql
CREATE TABLE IF NOT EXISTS book_vectors (
    book_id BIGINT PRIMARY KEY,
    fingerprint VARCHAR(64) NOT NULL,
    embedding VECTOR(512) NOT NULL,
    updated_at DATETIME NOT NULL
) ORGANIZATION = HEAP;

CREATE VECTOR INDEX idx_book_vectors ON book_vectors (embedding)
WITH (DISTANCE=cosine, TYPE=hnsw, LIB=vsag);
```

- 模型 `BAAI/bge-small-zh-v1.5` 的隐层维度为 512，建表维度与模型维度不一致时直接报错，避免写入错向量。
- `fingerprint` 是书名、作者、分类、简介的 SHA-256；内容没变就不重复编码。
- 索引在空表上先建，随后增量写入；HNSW 异步构建期间若近似查询为空，检索会自动退回精确距离扫描，保证刚重建完也能查。

## 3. 环境准备

`pylibseekdb` 目前只发布 Linux x86_64 轮子，Windows 原生 Python 装不上；请用 WSL2 Ubuntu（和组长一致）或在组长已验证的环境运行。Python 3.12。

```bash
python3 -m venv .venv
. .venv/bin/activate
pip install -r requirements.txt
pip install -r requirements-search.txt
# CPU 版 PyTorch，避免默认源拉取 CUDA 依赖
pip install torch --index-url https://download.pytorch.org/whl/cpu
```

首次运行会下载约 95 MB 的模型到 HuggingFace 缓存：

```bash
python -c "from huggingface_hub import snapshot_download; snapshot_download('BAAI/bge-small-zh-v1.5')"
# 国内网络可用镜像：
HF_ENDPOINT=https://hf-mirror.com python -c "from huggingface_hub import snapshot_download; snapshot_download('BAAI/bge-small-zh-v1.5')"
```

模型和缓存留在运行检索的机器上，不提交仓库。已提前下载时可指定本地目录：

```bash
export LIBRARY_SEARCH_MODEL=/path/to/bge-small-zh-v1.5
```

可配置项：

| 变量 | 默认 | 说明 |
| --- | --- | --- |
| `LIBRARY_SEARCH_MODEL` | `BAAI/bge-small-zh-v1.5` | 模型名或本地目录 |
| `LIBRARY_SEARCH_DEVICE` | `cpu` | 可设为 `cuda` |
| `LIBRARY_SEARCH_LIMIT` | `10` | 返回条数，1–100 |
| `LIBRARY_SEARCH_MIN_SCORE` | `0.45` | 余弦相似度阈值，低于该值不返回 |

## 4. 索引初始化与维护

先按 README 初始化业务库，再建向量表并全量编码：

```bash
python web.py init --db .library-db
python search_index.py init    --db .library-db   # 建表 + HNSW 索引
python search_index.py rebuild --db .library-db   # 清空并重编码全部图书
python search_index.py status  --db .library-db   # 图书数 / 向量数 / 待同步数
python search_index.py search  --db .library-db "讲并发控制和事务回滚的书"
```

日常不需要手工同步。每次语义检索前会执行一次增量校对：

1. 读取 `books`、`authors`、`categories` 的当前内容，计算指纹；
2. 与 `book_vectors` 比对，新增或简介变更的图书重新编码，已删除的图书删向量；
3. 只提交向量维护语句，随后用查询向量做近似检索。

因此管理员在页面上新增、修改、删除图书后，下一次搜索就能反映，不需要重启服务。`search_index.py sync` 只在不想等下一次搜索、需要立即同步时使用。

## 5. 接入 Web

A 的 `web.py` 已留出钩子，启动时指定模块名即可：

```bash
LIBRARY_SEARCH_MODULE=search LIBRARY_SECRET_KEY=... python web.py serve --db .library-db
```

调用链：`GET /search?q=...` → `semantic_search(g.db, q)` 返回 ID → `catalog_rows` 用 `WHERE b.visible=TRUE [AND b.category_id=...] [AND b.available>0]` 过滤并 JOIN 业务表 → 页面展示实时库存。

接口字段与 A 对齐：搜索只返回 `id`；`/api/books/search` 仍由 Web 层输出 `id/title/category/available`，语义模块不新增字段。

## 6. 效果与验证

环境：4 vCPU Linux，Python 3.12，bge-small-zh-v1.5，种子数据三本书。

| 自然语言查询 | 返回 | 相似度 |
| --- | --- | --- |
| 想借一本讲并发控制和事务回滚的书 | ID=1《数据库事务入门》 | 0.606 |
| 实体关系图与规范化的书 | ID=2《关系数据库设计》 | 0.684 |
| 有没有讲宇宙探险的小说 | ID=3《星际漫游》 | 0.566 |
| 红烧肉怎么做 | 无结果 | 最高 0.208 |

未设置阈值时，这三条查询还会带出相似度 0.4 左右的邻近图书；默认 0.45 后只保留真正相关的结果，可在联调时用环境变量调整。

自动化测试：

```bash
python search_smoke.py                              # 字符哈希编码，验证索引管道，无需模型
python search_smoke.py --model /path/to/model       # 真实 bge 模型，验证语义排序与阈值
```

覆盖：三条查询命中、无关查询被过滤、简介修改后增量更新且不重复、新增图书自动入库、删除图书清理向量、库存为零时 Web 过滤层显示不可借、还书恢复可借、下架图书保留向量。

完整流程（使用 A 分支的 `web.py` 和组长的 `loans.py`，Flask test client 实测）：

1. 管理员会话搜「讲并发控制和事务回滚的书」→ `200`，只返回 ID=1，`available=1`；
2. `POST /api/loans` 读者 2 借书 → `201`，生成借阅记录；
3. 再搜同一句 → `available=0`，页面显示不可借；带 `available=1` 过滤时结果为空；
4. 读者 3 再借 → `409 图书不可借或库存不足`；
5. 管理员还书 → `200`，再搜恢复 `available=1`；
6. 读者 2 的个人记录有 1 条 `returned`，读者 3 为 0 条，记录隔离成立。

## 7. 性能与限制

- 首次查询要加载模型，4 vCPU 上约 20 秒；之后单次查询 0.01–0.10 秒，进程内模型只加载一次。演示或录屏前先随便搜一次预热。
- 3 本书全量重建约 28 秒，主要耗时也在模型加载；图书规模到几百本时编码仍是秒级。
- 全量校对是每次搜索前的一次全表指纹比对，当前规模可忽略；图书上万本时可改为变更钩子触发或定时同步。
- 首版只支持单一模型和 512 维索引；换模型必须重建向量表并同步修改 `VECTOR_DIMENSION`。
- 检索返回的 ID 可能包含已下架图书，由 Web 层按 `visible` 过滤；这是有意设计，避免上下架触发重新编码。

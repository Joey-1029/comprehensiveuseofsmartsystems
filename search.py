"""中文语义找书：bge-small-zh-v1.5 向量 + SeekDB HNSW 索引。

Web 层调用 ``semantic_search(connection, query)``，拿到按相似度排序的图书 ID，
再按可见性、分类和可借量过滤并 JOIN 业务表，所以库存始终读实时数据。

向量仓库与业务表分离（book_vectors），以 books.id 关联；图书新增、修改、
删除后由 ``reconcile`` 按内容指纹增量同步，检索前自动执行一次。
"""
from __future__ import annotations

import hashlib
import os
import threading

VECTOR_DIMENSION = 512
DEFAULT_MODEL = "BAAI/bge-small-zh-v1.5"
DEFAULT_LIMIT = 10
DEFAULT_MIN_SCORE = 0.45
MAX_TEXT = 512

BOOKS_SQL = (
    "SELECT b.id,b.title,a.name,c.name,b.description "
    "FROM books b JOIN authors a ON a.id=b.author_id "
    "JOIN categories c ON c.id=b.category_id"
)

CREATE_TABLE_SQL = f"""CREATE TABLE IF NOT EXISTS book_vectors (
    book_id BIGINT PRIMARY KEY,
    fingerprint VARCHAR(64) NOT NULL,
    embedding VECTOR({VECTOR_DIMENSION}) NOT NULL,
    updated_at DATETIME NOT NULL
) ORGANIZATION = HEAP"""

CREATE_INDEX_SQL = f"""CREATE VECTOR INDEX idx_book_vectors ON book_vectors (embedding)
WITH (DISTANCE=cosine, TYPE=hnsw, LIB=vsag)"""


class SearchError(RuntimeError):
    """检索不可用或索引状态异常，Web 层可直接展示该消息。"""


# ---------------------------------------------------------------- 文本与向量

def book_text(title, author, category, description):
    """拼出用于编码的图书文本；标题放最前，避免长简介截断后丢失书名。"""
    parts = [title, author, category, description or ""]
    return "。".join(str(part).strip() for part in parts if str(part).strip())


def fingerprint(title, author, category, description):
    payload = "\x1f".join((title, author, category, description or ""))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def vector_literal(values):
    """SeekDB 以字符串接收 VECTOR，列值用方括号包裹。"""
    return "[" + ",".join(f"{value:.7f}" for value in values) + "]"


# ---------------------------------------------------------------- 编码器

class Embedder:
    """惰性加载的 bge 编码器，CLS 池化后做 L2 归一化。"""

    def __init__(self, model_name=None, device=None):
        name = model_name or os.environ.get("LIBRARY_SEARCH_MODEL") or DEFAULT_MODEL
        device = device or os.environ.get("LIBRARY_SEARCH_DEVICE") or "cpu"
        try:
            import torch
            from transformers import AutoModel, AutoTokenizer
        except ImportError as exc:  # pragma: no cover - 环境缺失时的提示
            raise SearchError("语义检索依赖未安装，请参考 docs/semantic-search.md") from exc
        self._torch = torch
        try:
            self.tokenizer = AutoTokenizer.from_pretrained(name)
            self.model = AutoModel.from_pretrained(name).to(device).eval()
        except Exception as exc:
            raise SearchError(f"无法加载中文向量模型 {name}: {exc}") from exc
        self.device = device
        self.name = name
        self.dimension = int(self.model.config.hidden_size)
        if self.dimension != VECTOR_DIMENSION:
            raise SearchError(
                f"模型维度 {self.dimension} 与索引维度 {VECTOR_DIMENSION} 不一致"
            )

    def encode(self, texts, batch_size=32):
        torch = self._torch
        vectors = []
        for start in range(0, len(texts), batch_size):
            batch = [text[:MAX_TEXT * 4] for text in texts[start:start + batch_size]]
            encoded = self.tokenizer(
                batch, padding=True, truncation=True, max_length=MAX_TEXT,
                return_tensors="pt",
            ).to(self.device)
            with torch.inference_mode():
                hidden = self.model(**encoded).last_hidden_state[:, 0]
                hidden = torch.nn.functional.normalize(hidden, p=2, dim=1)
            vectors.extend(hidden.cpu().tolist())
        return vectors


_embedder = None
_embedder_lock = threading.Lock()


def get_embedder():
    global _embedder
    with _embedder_lock:
        if _embedder is None:
            _embedder = Embedder()
        return _embedder


def set_embedder(encoder):
    """替换编码函数（测试或无模型环境）；encoder: list[str] -> list[list[float]]。"""
    global _embedder
    with _embedder_lock:
        _embedder = encoder


def get_model_name():
    """当前生效的模型名或路径，用于状态检查和文档说明。"""
    if isinstance(_embedder, Embedder):
        return _embedder.name
    return os.environ.get("LIBRARY_SEARCH_MODEL") or DEFAULT_MODEL


# ---------------------------------------------------------------- 索引维护

_maintenance_lock = threading.Lock()
_schema_ready = False


def ensure_schema(connection, force=False):
    """建向量表并补 HNSW 索引；重复调用安全。"""
    global _schema_ready
    if _schema_ready and not force:
        return
    cursor = connection.cursor()
    try:
        cursor.execute(CREATE_TABLE_SQL)
        cursor.execute("SHOW INDEX FROM book_vectors")
        indexes = cursor.fetchall()
        if not any("VECTOR" in str(row).upper() for row in indexes):
            cursor.execute(CREATE_INDEX_SQL)
        connection.commit()
        _schema_ready = True
    finally:
        cursor.close()


def _plan(connection):
    """比较业务表与向量表的指纹，给出待写入和待删除的图书。"""
    cursor = connection.cursor()
    try:
        cursor.execute(BOOKS_SQL)
        books = {int(row[0]): tuple(row) for row in cursor.fetchall()}
        cursor.execute("SELECT book_id,fingerprint FROM book_vectors")
        existing = {int(row[0]): row[1] for row in cursor.fetchall()}
    finally:
        cursor.close()
    stale = [book_id for book_id in existing if book_id not in books]
    pending = []
    for book_id, row in books.items():
        mark = fingerprint(row[1], row[2], row[3], row[4])
        if existing.get(book_id) != mark:
            pending.append((book_id, mark, row))
    return books, existing, pending, stale


def drift(connection):
    """不加载模型，返回索引与业务表的差异数量。"""
    ensure_schema(connection)
    _, _, pending, stale = _plan(connection)
    return {"pending": len(pending), "stale": len(stale)}


def _encode(encoder, texts):
    """兼容 Embedder 实例和 list[str] -> list[list[float]] 的测试编码函数。"""
    if hasattr(encoder, "encode"):
        return encoder.encode(texts)
    return encoder(texts)


def reconcile(connection, encoder=None, *, replace_all=False):
    """把新增/变更的图书写进向量表，删除已不存在的图书。

    返回 {"added": n, "updated": n, "removed": n}。调用方连接上不应有
    未提交的业务写入；本函数只提交自己的向量维护语句。
    """
    encoder = encoder or get_embedder()
    with _maintenance_lock:
        ensure_schema(connection)
        books, existing, pending, stale = _plan(connection)
        if replace_all:
            pending = [(book_id, fingerprint(*row[1:]), row) for book_id, row in books.items()]
        if not pending and not stale:
            return {"added": 0, "updated": 0, "removed": 0}
        texts = [book_text(row[1], row[2], row[3], row[4]) for _, _, row in pending]
        vectors = _encode(encoder, texts) if texts else []
        if len(vectors) != len(pending):
            raise SearchError("编码器返回的向量数量不正确")
        cursor = connection.cursor()
        removed = 0
        added = updated = 0
        try:
            for book_id in stale:
                cursor.execute(f"DELETE FROM book_vectors WHERE book_id={int(book_id)}")
                removed += 1
            for (book_id, mark, _), vector in zip(pending, vectors):
                if len(vector) != VECTOR_DIMENSION:
                    raise SearchError("编码器返回的向量维度不正确")
                cursor.execute(
                    "REPLACE INTO book_vectors (book_id,fingerprint,embedding,updated_at) "
                    f"VALUES ({int(book_id)},'{mark}','{vector_literal(vector)}',UTC_TIMESTAMP())"
                )
                if book_id in existing:
                    updated += 1
                else:
                    added += 1
            connection.commit()
        except Exception:
            connection.rollback()
            raise
        finally:
            cursor.close()
    return {"added": added, "updated": updated, "removed": removed}


def rebuild(connection, encoder=None):
    """先完成全部编码，再用同一事务替换索引数据。"""
    return reconcile(connection, encoder, replace_all=True)


# ---------------------------------------------------------------- 查询

def _limit(value):
    if value is None:
        value = os.environ.get("LIBRARY_SEARCH_LIMIT", DEFAULT_LIMIT)
    try:
        value = int(value)
    except (TypeError, ValueError):
        raise SearchError("检索条数配置无效")
    if not 1 <= value <= 100:
        raise SearchError("检索条数须在 1 到 100 之间")
    return value


def _min_score(value):
    if value is None:
        value = os.environ.get("LIBRARY_SEARCH_MIN_SCORE", DEFAULT_MIN_SCORE)
    try:
        value = float(value)
    except (TypeError, ValueError):
        raise SearchError("相似度阈值配置无效")
    if not -1.0 <= value <= 1.0:
        raise SearchError("相似度阈值须在 -1 到 1 之间")
    return value


def semantic_search(connection, query_text, limit=None, min_score=None, encoder=None, *,
                    candidate_ids=None):
    """自然语言查询，返回按相似度降序的图书 ID 列表。

    仅负责向量召回；可见性、分类、可借量由 Web 层用实时业务表过滤。
    """
    term = (query_text or "").strip()
    if not term or candidate_ids == []:
        return []
    limit = _limit(limit)
    threshold = _min_score(min_score)
    encoder = encoder or get_embedder()
    reconcile(connection, encoder)
    query_vector = _encode(encoder, [term])[0]
    if len(query_vector) != VECTOR_DIMENSION:
        raise SearchError("查询向量维度不正确")
    literal = vector_literal(query_vector)
    candidates = max(limit * 3, 20)
    sql = (
        "SELECT book_id, cosine_distance(embedding, '{vec}') AS distance "
        "FROM book_vectors ORDER BY distance APPROXIMATE LIMIT {k}"
    ).format(vec=literal, k=candidates)
    cursor = connection.cursor()
    try:
        if candidate_ids is not None:
            ids = ",".join(str(int(book_id)) for book_id in candidate_ids)
            cursor.execute(
                f"SELECT book_id, cosine_distance(embedding, '{literal}') AS distance "
                f"FROM book_vectors WHERE book_id IN ({ids}) ORDER BY distance, book_id LIMIT {limit}"
            )
            rows = cursor.fetchall()
        else:
            rows = _unfiltered_rows(cursor, sql, literal, candidates)
    finally:
        cursor.close()
    return [int(book_id) for book_id, distance in rows
            if 1.0 - float(distance) >= threshold][:limit]


def _unfiltered_rows(cursor, sql, literal, candidates):
    try:
        cursor.execute(sql)
        rows = cursor.fetchall()
    except Exception:
        rows = []
    if not rows:
        cursor.execute(
            f"SELECT book_id, cosine_distance(embedding, '{literal}') AS distance "
            f"FROM book_vectors ORDER BY distance LIMIT {candidates}"
        )
        rows = cursor.fetchall()
    return rows

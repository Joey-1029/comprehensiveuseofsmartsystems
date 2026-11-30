"""维护中文语义索引：初始化、全量重建、增量同步、状态检查与试查。

    python search_index.py init    --db .library-db
    python search_index.py rebuild --db .library-db
    python search_index.py sync    --db .library-db
    python search_index.py status  --db .library-db
    python search_index.py search  --db .library-db "讲并发控制的书"

init 只建向量表和 HNSW 索引；rebuild 会清空后重新编码全部图书。
Web 启动后每次语义检索也会自动做一次增量同步，正常使用无需手工 sync。
"""
import argparse
from pathlib import Path

import pylibseekdb as db

import search


def open_database(path):
    directory = Path(path).expanduser().resolve()
    directory.mkdir(parents=True, exist_ok=True)
    db.open(str(directory))
    return db.connect()


def counts(connection):
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM books")
        books = int(cursor.fetchone()[0])
        cursor.execute("SELECT COUNT(*) FROM book_vectors")
        vectors = int(cursor.fetchone()[0])
    finally:
        cursor.close()
    return books, vectors


def command_init(connection):
    search.ensure_schema(connection, force=True)
    books, vectors = counts(connection)
    print(f"向量表就绪：books={books} vectors={vectors} 维度={search.VECTOR_DIMENSION}")


def command_rebuild(connection):
    result = search.rebuild(connection)
    books, vectors = counts(connection)
    print(f"全量重建完成：新增 {result['added']}，更新 {result['updated']}，"
          f"删除 {result['removed']}；books={books} vectors={vectors}")


def command_sync(connection):
    result = search.reconcile(connection)
    books, vectors = counts(connection)
    print(f"增量同步完成：新增 {result['added']}，更新 {result['updated']}，"
          f"删除 {result['removed']}；books={books} vectors={vectors}")


def command_status(connection):
    books, vectors = counts(connection)
    diff = search.drift(connection)
    print(f"模型：{search.get_model_name()}（{search.VECTOR_DIMENSION} 维）")
    print(f"业务图书 {books} 本，向量 {vectors} 条，待写入 {diff['pending']}，"
          f"待删除 {diff['stale']}")


def command_search(connection, text, limit, min_score):
    ids = search.semantic_search(connection, text, limit=limit, min_score=min_score)
    if not ids:
        print("没有达到相似度阈值的结果")
        return
    placeholders = ",".join(str(item) for item in ids)
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT id,title,available,total,visible FROM books "
                       f"WHERE id IN ({placeholders})")
        rows = {int(row[0]): row for row in cursor.fetchall()}
        for rank, book_id in enumerate(ids, 1):
            row = rows.get(book_id)
            if row is None:
                continue
            print(f"{rank:>2}. ID={book_id} 《{row[1]}》 可借 {row[2]}/{row[3]} "
                  f"可见={bool(row[4])}")
    finally:
        cursor.close()


def main():
    parser = argparse.ArgumentParser(description="智能图书馆中文语义索引")
    parser.add_argument("command", choices=("init", "rebuild", "sync", "status", "search"))
    parser.add_argument("--db", default=".library-db", help="SeekDB 数据目录")
    parser.add_argument("--limit", type=int, default=search.DEFAULT_LIMIT)
    parser.add_argument("--min-score", type=float, default=search.DEFAULT_MIN_SCORE)
    parser.add_argument("text", nargs="?", help="search 命令的中文查询")
    args = parser.parse_args()
    if args.command == "search" and not args.text:
        parser.error("search 需要查询文本")

    connection = open_database(args.db)
    try:
        if args.command == "init":
            command_init(connection)
        elif args.command == "rebuild":
            command_rebuild(connection)
        elif args.command == "sync":
            command_sync(connection)
        elif args.command == "status":
            command_status(connection)
        else:
            command_search(connection, args.text, args.limit, args.min_score)
    finally:
        connection.close()
        db.close()


if __name__ == "__main__":
    main()

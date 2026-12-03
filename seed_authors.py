"""把常用作者补进已有数据库，可重复执行，不会覆盖已有作者。

用法：python seed_authors.py --db ~/library-web-db
"""
import argparse
from pathlib import Path

import pylibseekdb as db

AUTHORS = [
    (1, "实验作者甲"), (2, "实验作者乙"), (3, "张明远"), (4, "李文静"),
    (5, "陈思远"), (6, "刘自强"), (7, "赵雅琴"), (8, "周立新"),
]


def text(value):
    return "CONVERT(X'%s' USING utf8mb4)" % value.encode("utf-8").hex()


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--db", default=".library-db")
    args = parser.parse_args()
    db.open(str(Path(args.db).expanduser().resolve()))
    connection = db.connect()
    added, existing = [], []
    try:
        cursor = connection.cursor()
        for author_id, name in AUTHORS:
            cursor.execute(f"SELECT id,name FROM authors WHERE id={author_id} "
                           f"OR name={text(name)}")
            row = cursor.fetchone()
            if row:
                existing.append(f"{row[0]} {row[1]}")
                continue
            cursor.execute(f"INSERT INTO authors (id,name) VALUES ({author_id},{text(name)})")
            added.append(f"{author_id} {name}")
        connection.commit()
        cursor.close()
    finally:
        connection.close()
        db.close()
    print("新增 %d 位作者：%s" % (len(added), "、".join(added) or "（无）"))
    print("已存在 %d 位：%s" % (len(existing), "、".join(existing) or "（无）"))


if __name__ == "__main__":
    main()
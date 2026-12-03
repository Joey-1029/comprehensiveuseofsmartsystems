"""把常用图书分类补进已有数据库，可重复执行，不会覆盖已有分类。

用法：python seed_categories.py --db ~/library-web-db
"""
import argparse
from pathlib import Path

import pylibseekdb as db

CATEGORIES = [
    (1, "计算机"), (2, "文学"), (3, "数学"), (4, "物理"), (5, "化学"), (6, "生物"),
    (7, "历史"), (8, "哲学"), (9, "经济管理"), (10, "艺术"), (11, "外语"), (12, "科普"),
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
        for category_id, name in CATEGORIES:
            cursor.execute(f"SELECT id,name FROM categories WHERE id={category_id} "
                           f"OR name={text(name)}")
            row = cursor.fetchone()
            if row:
                existing.append(f"{row[0]} {row[1]}")
                continue
            cursor.execute(f"INSERT INTO categories (id,name) VALUES ({category_id},{text(name)})")
            added.append(f"{category_id} {name}")
        connection.commit()
        cursor.close()
    finally:
        connection.close()
        db.close()
    print("新增 %d 个分类：%s" % (len(added), "、".join(added) or "（无）"))
    print("已存在 %d 个：%s" % (len(existing), "、".join(existing) or "（无）"))


if __name__ == "__main__":
    main()
"""语义索引冒烟测试：python search_smoke.py            # 无模型，字符哈希编码
                     python search_smoke.py --model DIR # 真实 bge 模型
"""
import argparse
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import pylibseekdb as db

import search


def load_sql(connection, *names):
    cursor = connection.cursor()
    try:
        for name in names:
            script = Path(__file__).with_name(name).read_text(encoding="utf-8")
            for statement in script.split(";"):
                if statement.strip():
                    cursor.execute(statement)
        connection.commit()
    finally:
        cursor.close()


def lexical_encoder(texts):
    """按汉字重合度做字符哈希向量，只用于验证索引与排序管道。"""
    vectors = []
    for text in texts:
        values = [0.0] * search.VECTOR_DIMENSION
        for char in text:
            if not char.strip():
                continue
            values[(ord(char) * 131) % search.VECTOR_DIMENSION] += 1.0
        norm = math.sqrt(sum(value * value for value in values)) or 1.0
        vectors.append([value / norm for value in values])
    return vectors


def vector_count(connection):
    cursor = connection.cursor()
    try:
        cursor.execute("SELECT COUNT(*) FROM book_vectors")
        return int(cursor.fetchone()[0])
    finally:
        cursor.close()


def run(connection, encoder, real_model):
    search.set_embedder(encoder)
    search.ensure_schema(connection, force=True)
    result = search.rebuild(connection)
    assert result["added"] == 12, result
    assert vector_count(connection) == 12

    def top(text):
        ids = search.semantic_search(connection, text, min_score=0.0)
        assert ids, text
        return ids[0]

    assert top("并发控制和事务回滚") == 1
    assert top("实体关系图与规范化") == 2
    assert top("星系冒险故事") == 3
    print("PASS: 三条自然语言查询各自命中正确图书")

    if real_model:
        unrelated = search.semantic_search(connection, "怎么做红烧肉")
        assert unrelated == [], unrelated
        print("PASS: 无关查询被相似度阈值过滤")

    # 修改简介后，检索前自动增量同步。
    cursor = connection.cursor()
    cursor.execute("UPDATE books SET description='重点讲解索引优化和执行计划。' WHERE id=2")
    connection.commit()
    cursor.close()
    assert vector_count(connection) == 12
    assert search.drift(connection) == {"pending": 1, "stale": 0}
    assert top("索引优化和执行计划") == 2
    assert search.drift(connection) == {"pending": 0, "stale": 0}
    print("PASS: 简介修改后增量更新向量，条目不重复")

    # 新增图书可被检索。
    cursor = connection.cursor()
    cursor.execute("INSERT INTO authors VALUES (3,'实验作者丙')")
    cursor.execute("INSERT INTO books VALUES (4,'索引原理',3,1,'讲解 B 树和倒排索引。',1,1,TRUE)")
    connection.commit()
    cursor.close()
    assert top("B 树和倒排索引") == 4
    assert vector_count(connection) == 13
    print("PASS: 新增图书无需手工命令即可进入索引")

    # 删除图书后向量同步移除。
    cursor = connection.cursor()
    cursor.execute("DELETE FROM books WHERE id=4")
    connection.commit()
    cursor.close()
    ids = search.semantic_search(connection, "B 树和倒排索引", min_score=0.0)
    assert 4 not in ids
    assert vector_count(connection) == 12
    print("PASS: 删除图书后向量被清理")

    # 库存变化不写向量，检索仍返回 ID，由 Web 层读实时库存。
    cursor = connection.cursor()
    cursor.execute("UPDATE books SET available=0 WHERE id=1")
    connection.commit()
    cursor.execute("SELECT available,total FROM books WHERE id=1")
    assert tuple(cursor.fetchone()) == (0, 1)
    cursor.close()
    ids = search.semantic_search(connection, "并发控制和事务回滚", min_score=0.0)
    assert 1 in ids
    placeholders = ",".join(str(item) for item in ids)
    cursor = connection.cursor()
    cursor.execute("SELECT id FROM books WHERE visible=TRUE AND available>0 "
                   f"AND id IN ({placeholders})")
    assert 1 not in [row[0] for row in cursor.fetchall()]
    cursor.close()
    print("PASS: 库存为零时 Web 过滤层显示不可借")
    cursor = connection.cursor()
    cursor.execute("UPDATE books SET available=available+1 WHERE id=1")
    connection.commit()
    cursor.execute("SELECT available FROM books WHERE id=1")
    assert cursor.fetchone()[0] == 1
    cursor.close()
    print("PASS: 借出与归还只改库存，语义结果始终读实时可借量")
    assert search.semantic_search(connection, "   ") == []

    # 下架图书仍保留向量（Web 层按 visible 过滤），重新上架无需重建。
    cursor = connection.cursor()
    cursor.execute("UPDATE books SET visible=FALSE WHERE id=3")
    connection.commit()
    cursor.close()
    assert 3 in search.semantic_search(connection, "星系冒险故事", min_score=0.0)
    assert search.semantic_search(
        connection, "星系冒险故事", limit=1, min_score=-1, candidate_ids=[2],
    ) == [2]
    cursor = connection.cursor()
    cursor.execute("SELECT book_id,fingerprint FROM book_vectors ORDER BY book_id")
    before = list(cursor.fetchall())
    try:
        search.rebuild(connection, encoder=lambda texts: [])
    except search.SearchError:
        pass
    else:
        raise AssertionError("Expected rebuild to reject invalid encoder output")
    cursor.execute("SELECT book_id,fingerprint FROM book_vectors ORDER BY book_id")
    assert list(cursor.fetchall()) == before
    cursor.close()
    print("PASS: 可见性由 Web 层过滤，向量无需随上/下架重建")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--model", help="本地 bge 模型目录；缺省用字符哈希编码")
    args = parser.parse_args()
    with TemporaryDirectory(prefix="library-search-") as directory:
        db.open(directory)
        connection = db.connect()
        try:
            load_sql(connection, "schema.sql", "seed.sql")
            if args.model:
                run(connection, search.Embedder(args.model), True)
            else:
                run(connection, lexical_encoder, False)
        finally:
            connection.close()
            db.close()
    print("PASS: 语义索引初始化、同步、检索与库存联动")


if __name__ == "__main__":
    main()

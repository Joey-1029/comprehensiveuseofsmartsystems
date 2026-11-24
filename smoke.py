"""Run against an isolated SeekDB instance: python smoke.py."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier

import pylibseekdb as db

from loans import LoanError, borrow, close_loan, renew


def rejected(operation, *args):
    try:
        operation(*args)
    except LoanError:
        return
    raise AssertionError("Expected LoanError")


def race_for_last_copy():
    barrier = Barrier(2, timeout=10)

    def attempt(reader):
        connection = db.connect()
        try:
            barrier.wait()
            return borrow(connection, 1, reader, 1)
        except LoanError as exc:
            assert str(exc) == "图书不可借或库存不足"
            return None
        finally:
            connection.close()

    with ThreadPoolExecutor(max_workers=2) as executor:
        results = list(executor.map(attempt, (2, 3)))
    winners = [loan_id for loan_id in results if loan_id is not None]
    assert len(winners) == 1, results
    return winners[0]


def run(connection):
    cursor = connection.cursor()
    for name in ("schema.sql", "seed.sql"):
        script = Path(__file__).with_name(name).read_text(encoding="utf-8")
        for statement in script.split(";"):
            if statement.strip():
                cursor.execute(statement)
    connection.commit()
    rejected(borrow, connection, 2, 2, 1)
    loan = borrow(connection, 1, 2, 1)
    rejected(borrow, connection, 1, 2, 1)
    rejected(borrow, connection, 1, 3, 1)
    cursor.execute("SELECT available FROM books WHERE id=1")
    assert cursor.fetchone()[0] == 0
    cursor.execute("SELECT COUNT(*) FROM loans")
    assert cursor.fetchone()[0] == 1
    connection.commit()
    renew(connection, 1, loan)
    rejected(renew, connection, 1, loan)
    close_loan(connection, 1, loan)
    rejected(close_loan, connection, 1, loan)
    cursor.execute("SELECT b.available,l.status FROM books b JOIN loans l ON l.book_id=b.id")
    assert tuple(cursor.fetchone()) == (1, "returned")
    cursor.execute("SELECT book_id,COUNT(*) FROM loans GROUP BY book_id")
    assert tuple(cursor.fetchone()) == (1, 1)
    connection.commit()
    lost_loan = race_for_last_copy()
    cursor.execute("SELECT available FROM books WHERE id=1")
    assert cursor.fetchone()[0] == 0
    cursor.execute("SELECT COUNT(*) FROM loans WHERE book_id=1 AND status='open'")
    assert cursor.fetchone()[0] == 1
    connection.commit()
    close_loan(connection, 1, lost_loan, "lost")
    cursor.execute("SELECT total,available FROM books WHERE id=1")
    assert tuple(cursor.fetchone()) == (0, 0)
    cursor.close()


if __name__ == "__main__":
    with TemporaryDirectory(prefix="library-seekdb-") as directory:
        db.open(directory)
        connection = db.connect()
        try:
            run(connection)
        finally:
            connection.close()
            db.close()
    print("PASS: SQL, lending, renewal, returns, loss, permissions, JOIN, aggregation, concurrent lending")

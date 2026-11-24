"""Run against an isolated SeekDB instance: python smoke.py."""
from pathlib import Path
from tempfile import TemporaryDirectory

import pylibseekdb as db

from loans import LoanError, borrow, close_loan, renew


def rejected(operation, *args):
    try:
        operation(*args)
    except LoanError:
        return
    raise AssertionError("Expected LoanError")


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
    lost_loan = borrow(connection, 1, 3, 1)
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
    print("PASS: SQL, lending, renewal, returns, loss, permissions, JOIN, aggregation")

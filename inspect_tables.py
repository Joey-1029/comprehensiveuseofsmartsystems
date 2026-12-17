"""Print the library's business tables and records for acceptance testing."""

import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import pylibseekdb as db


BUSINESS_TABLES = ("authors", "books", "categories", "loans", "users")


def inspect(directory, initialize, table, record_id):
    db.open(str(directory))
    try:
        connection = db.connect()
        try:
            cursor = connection.cursor()
            try:
                if initialize:
                    for name in ("schema.sql", "seed.sql"):
                        script = Path(__file__).with_name(name).read_text(encoding="utf-8")
                        for statement in script.split(";"):
                            if statement.strip():
                                cursor.execute(statement)
                    connection.commit()

                cursor.execute("SHOW TABLES")
                names = [row[0] for row in cursor.fetchall()]
                print("SHOW TABLES")
                print(", ".join(names))

                for name in (table,) if table else BUSINESS_TABLES:
                    cursor.execute(f"SHOW COLUMNS FROM {name}")
                    columns = [row[0] for row in cursor.fetchall()]
                    condition = f" WHERE id = {record_id}" if record_id is not None else ""
                    sql = f"SELECT * FROM {name}{condition} ORDER BY id"
                    cursor.execute(sql)
                    records = cursor.fetchall()
                    print(f"\n{sql}")
                    print(" | ".join(columns))
                    for row in records:
                        print(" | ".join("NULL" if value is None else str(value) for value in row))
                    print(f"{len(records)} rows")
            finally:
                cursor.close()
        finally:
            connection.close()
    finally:
        db.close()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--table", choices=BUSINESS_TABLES)
    parser.add_argument("--id", type=int, dest="record_id")
    parser.add_argument("--db", type=Path, help="Existing SeekDB directory, with the Web service stopped")
    args = parser.parse_args()
    if args.record_id is not None and (not args.table or not 0 < args.record_id < 2**63):
        parser.error("--id requires --table and a positive BIGINT")
    if args.db is not None:
        directory = args.db.resolve()
        if not (directory / "store").is_dir():
            parser.error("--db must point to an existing SeekDB directory")
        inspect(directory, False, args.table, args.record_id)
    else:
        with TemporaryDirectory(prefix="library-inspect-") as directory:
            inspect(Path(directory), True, args.table, args.record_id)


if __name__ == "__main__":
    main()

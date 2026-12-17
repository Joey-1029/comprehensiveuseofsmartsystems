"""Transactional lending service. The caller owns the connection."""
from datetime import datetime, timedelta, timezone


class LoanError(ValueError):
    """A rejected lending operation that the UI can explain."""


def _now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


def _id(value):
    if type(value) is not int or not 0 < value < 2**63:
        raise LoanError("无效的记录编号")
    return value


def _date(value):
    return datetime.fromisoformat(value) if isinstance(value, str) else value


def _admin(cursor, actor_id):
    cursor.execute(f"SELECT role, active FROM users WHERE id={_id(actor_id)}")
    actor = cursor.fetchone()
    if actor is None or actor[0] != "admin" or not actor[1]:
        raise LoanError("需要管理员权限")


def borrow(connection, actor_id, reader_id, book_id):
    cursor = connection.cursor()
    try:
        # 借出事务统一提交库存扣减与借阅记录，办理前验证管理员权限。
        cursor.execute("START TRANSACTION")
        _admin(cursor, actor_id)
        # 锁定读者行，使同一读者的并发借出请求依次检查重复借阅与额度。
        cursor.execute(
            f"SELECT role, active FROM users WHERE id={_id(reader_id)} FOR UPDATE"
        )
        reader = cursor.fetchone()
        if reader is None or reader[0] != "reader" or not reader[1]:
            raise LoanError("读者不存在或无借阅资格")
        book_id = _id(book_id)
        now = _now()
        # 只检查未结案记录。同一本书不能重复借，同时最多借五本，有逾期则暂停新借。
        cursor.execute(
            f"SELECT book_id, due_at FROM loans WHERE reader_id={reader_id} AND status='open'",
        )
        active = cursor.fetchall()
        if any(row[0] == book_id for row in active):
            raise LoanError("该读者已借阅此书")
        if len(active) >= 5 or any(_date(row[1]) < now for row in active):
            raise LoanError("达到借阅上限或有逾期记录")
        # 不同读者也会竞争同一本书。将 available > 0 放进 UPDATE，
        # 让数据库在更新库存行时判断是否还能扣减，最后一册只会被扣一次。
        cursor.execute(
            f"UPDATE books SET available=available-1 WHERE id={book_id} AND visible=TRUE AND available>0",
        )
        # 实际更新一行才写借阅记录。更新零行表示本次没有扣到库存。
        cursor.execute("SELECT ROW_COUNT()")
        if cursor.fetchone()[0] != 1:
            raise LoanError("图书不可借或库存不足")
        # 新记录的状态为 open，到期时间为借出后 30 天。
        cursor.execute(
            "INSERT INTO loans (book_id,reader_id,borrowed_at,due_at,status) "
            f"VALUES ({book_id},{reader_id},'{now}','{now + timedelta(days=30)}','open')",
        )
        cursor.execute("SELECT LAST_INSERT_ID()")
        loan_id = cursor.fetchone()[0]
        connection.commit()
        return loan_id
    except Exception:
        # 例如库存已扣减但写记录失败，回滚会撤销本次事务的库存变更。
        connection.rollback()
        raise
    finally:
        cursor.close()


def close_loan(connection, actor_id, loan_id, status="returned"):
    if status not in ("returned", "lost", "damaged"):
        raise LoanError("无效的结案状态")
    cursor = connection.cursor()
    try:
        cursor.execute("START TRANSACTION")
        _admin(cursor, actor_id)
        # 锁定借阅记录。只有 open 状态可结案，防止同一记录重复还书。
        cursor.execute(f"SELECT book_id,status FROM loans WHERE id={_id(loan_id)} FOR UPDATE")
        loan = cursor.fetchone()
        if loan is None or loan[1] != "open":
            raise LoanError("借阅记录不存在或已结案")
        if status == "returned":
            # 归还使书重新可借，可借量加一，馆藏总量保持原值。
            cursor.execute(
                f"UPDATE books SET available=available+1 WHERE id={int(loan[0])} AND available<total",
            )
        else:
            # 丢失或损坏使馆藏少一册。可借量在借出时已扣减，结案时只减总量。
            cursor.execute(
                f"UPDATE books SET total=total-1 WHERE id={int(loan[0])} AND total>available",
            )
        cursor.execute("SELECT ROW_COUNT()")
        if cursor.fetchone()[0] != 1:
            raise LoanError("库存状态异常")
        # 写入结案状态和时间，再与库存变更一起提交，历史记录仍可查询。
        cursor.execute(
            f"UPDATE loans SET status='{status}', closed_at='{_now()}' WHERE id={loan_id}",
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()


def renew(connection, actor_id, loan_id):
    cursor = connection.cursor()
    try:
        cursor.execute("START TRANSACTION")
        _admin(cursor, actor_id)
        # 锁定记录并检查结案、逾期和续借次数，同一记录最多续借一次。
        cursor.execute(
            f"SELECT status,due_at,renewals FROM loans WHERE id={_id(loan_id)} FOR UPDATE"
        )
        loan = cursor.fetchone()
        if loan is None or loan[0] != "open" or _date(loan[1]) < _now() or loan[2] >= 1:
            raise LoanError("借阅已结案、已逾期或已续借")
        # 从原到期日延长 14 天，库存和借出时间保持原值。
        due_at = _date(loan[1]) + timedelta(days=14)
        cursor.execute(
            f"UPDATE loans SET due_at='{due_at}', renewals=renewals+1 WHERE id={loan_id}"
        )
        connection.commit()
        return due_at
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()

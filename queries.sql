-- 借阅明细 JOIN。个人记录使用服务端认证得到的读者 ID。
SELECT l.id, b.title, u.username, l.status, l.due_at
FROM loans l JOIN books b ON b.id=l.book_id JOIN users u ON u.id=l.reader_id
WHERE l.reader_id=2 ORDER BY l.id DESC;

-- 热门图书和借阅次数。
SELECT b.id,b.title,COUNT(l.id) AS loan_count
FROM books b LEFT JOIN loans l ON l.book_id=b.id
GROUP BY b.id,b.title ORDER BY loan_count DESC,b.id;

-- 按状态统计借阅记录。
SELECT status,COUNT(*) AS loan_count FROM loans GROUP BY status;

INSERT INTO authors VALUES (1,'实验作者甲'),(2,'实验作者乙');
INSERT INTO categories VALUES
(1,'计算机'),
(2,'文学'),
(3,'数学'),
(4,'物理'),
(5,'化学'),
(6,'生物'),
(7,'历史'),
(8,'哲学'),
(9,'经济管理'),
(10,'艺术'),
(11,'外语'),
(12,'科普');
INSERT INTO users (id,username,role) VALUES (1,'admin','admin'),(2,'reader_a','reader'),(3,'reader_b','reader');
INSERT INTO books VALUES
(1,'数据库事务入门',1,1,'介绍并发控制、隔离级别和事务回滚。',1,1,TRUE),
(2,'关系数据库设计',1,1,'介绍实体关系图、规范化和关系模式。',3,3,TRUE),
(3,'星际漫游',2,2,'讲述探索遥远星系的冒险故事。',2,2,TRUE);

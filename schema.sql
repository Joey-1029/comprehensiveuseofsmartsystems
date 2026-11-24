CREATE TABLE authors (id BIGINT PRIMARY KEY, name VARCHAR(120) NOT NULL);
CREATE TABLE categories (id BIGINT PRIMARY KEY, name VARCHAR(80) NOT NULL UNIQUE);
CREATE TABLE users (
    id BIGINT PRIMARY KEY,
    username VARCHAR(80) NOT NULL UNIQUE,
    role VARCHAR(12) NOT NULL CHECK (role IN ('admin','reader')),
    active BOOLEAN NOT NULL DEFAULT TRUE
);
CREATE TABLE books (
    id BIGINT PRIMARY KEY,
    title VARCHAR(200) NOT NULL,
    author_id BIGINT NOT NULL REFERENCES authors(id),
    category_id BIGINT NOT NULL REFERENCES categories(id),
    description TEXT NOT NULL,
    total INT NOT NULL CHECK (total >= 0),
    available INT NOT NULL,
    visible BOOLEAN NOT NULL DEFAULT TRUE,
    CONSTRAINT ck_book_availability CHECK (available >= 0 AND available <= total)
);
CREATE TABLE loans (
    id BIGINT AUTO_INCREMENT PRIMARY KEY,
    book_id BIGINT NOT NULL REFERENCES books(id),
    reader_id BIGINT NOT NULL REFERENCES users(id),
    borrowed_at DATETIME NOT NULL,
    due_at DATETIME NOT NULL,
    closed_at DATETIME,
    status VARCHAR(12) NOT NULL CHECK (status IN ('open','returned','lost','damaged')),
    renewals INT NOT NULL DEFAULT 0,
    INDEX idx_reader_status (reader_id, status, due_at),
    INDEX idx_loan_book (book_id)
);
CREATE INDEX idx_book_category ON books(category_id, visible);

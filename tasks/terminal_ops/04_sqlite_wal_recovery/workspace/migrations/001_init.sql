-- 001: initial inventory schema (2025-02)
CREATE TABLE products (
    id          INTEGER PRIMARY KEY,
    sku         TEXT    NOT NULL,
    name        TEXT    NOT NULL,
    qty_on_hand INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL
);

CREATE TABLE orders (
    id        INTEGER PRIMARY KEY,
    customer  TEXT NOT NULL,
    placed_at TEXT NOT NULL,
    status    TEXT NOT NULL DEFAULT 'open'
);

CREATE TABLE order_items (
    id               INTEGER PRIMARY KEY,
    order_id         INTEGER NOT NULL,
    product_id       INTEGER NOT NULL,
    qty              INTEGER NOT NULL,
    unit_price_cents INTEGER NOT NULL
);

PRAGMA user_version = 1;

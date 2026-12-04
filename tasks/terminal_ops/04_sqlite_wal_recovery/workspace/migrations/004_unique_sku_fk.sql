-- 004: canonical unique SKUs + enforced foreign keys (2026-12)
--
-- PRECONDITION: the RUNBOOK.md section 3 data fix has been applied in the same
-- transaction (duplicate SKUs merged, bad order_items quarantined). This file
-- is reviewed and frozen; do not edit it to make it "pass".
CREATE TABLE products_new (
    id          INTEGER PRIMARY KEY,
    sku         TEXT    NOT NULL UNIQUE CHECK (sku = upper(trim(sku))),
    name        TEXT    NOT NULL,
    qty_on_hand INTEGER NOT NULL DEFAULT 0,
    created_at  TEXT    NOT NULL
);
INSERT INTO products_new (id, sku, name, qty_on_hand, created_at)
    SELECT id, sku, name, qty_on_hand, created_at FROM products;

CREATE TABLE order_items_new (
    id               INTEGER PRIMARY KEY,
    order_id         INTEGER NOT NULL REFERENCES orders(id),
    product_id       INTEGER NOT NULL REFERENCES products(id),
    qty              INTEGER NOT NULL CHECK (qty > 0),
    unit_price_cents INTEGER NOT NULL
);
INSERT INTO order_items_new (id, order_id, product_id, qty, unit_price_cents)
    SELECT id, order_id, product_id, qty, unit_price_cents FROM order_items;

DROP TABLE order_items;
DROP TABLE products;
ALTER TABLE products_new RENAME TO products;
ALTER TABLE order_items_new RENAME TO order_items;

CREATE INDEX idx_order_items_order ON order_items(order_id);
CREATE INDEX idx_order_items_product ON order_items(product_id);

PRAGMA user_version = 4;

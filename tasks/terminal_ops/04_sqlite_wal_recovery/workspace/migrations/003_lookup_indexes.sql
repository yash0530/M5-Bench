-- 003: lookup indexes for the picking UI (2025-09)
CREATE INDEX idx_order_items_order ON order_items(order_id);
CREATE INDEX idx_products_sku ON products(sku);

PRAGMA user_version = 3;

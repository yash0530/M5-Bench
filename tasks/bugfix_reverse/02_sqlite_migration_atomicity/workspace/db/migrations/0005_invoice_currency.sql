ALTER TABLE invoices ADD COLUMN currency TEXT NOT NULL DEFAULT 'USD';
CREATE INDEX invoices_currency ON invoices (currency);

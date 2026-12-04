CREATE TABLE invoices (
    id          INTEGER PRIMARY KEY,
    account_id  INTEGER NOT NULL REFERENCES accounts (id),
    amount_cents INTEGER NOT NULL CHECK (amount_cents >= 0),
    status      TEXT NOT NULL DEFAULT 'open' CHECK (status IN ('open', 'paid', 'void'))
);
CREATE INDEX invoices_account ON invoices (account_id);

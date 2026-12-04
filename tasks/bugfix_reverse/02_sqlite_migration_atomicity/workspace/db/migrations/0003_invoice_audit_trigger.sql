-- Every status change is recorded; note the ';' inside the trigger body and
-- inside the string literal.
CREATE TABLE invoice_audit (
    id         INTEGER PRIMARY KEY,
    invoice_id INTEGER NOT NULL,
    change     TEXT NOT NULL
);

CREATE TRIGGER invoice_status_audit
AFTER UPDATE OF status ON invoices
WHEN old.status IS NOT new.status
BEGIN
    INSERT INTO invoice_audit (invoice_id, change)
    VALUES (new.id, old.status || ' -> ' || new.status || '; by trigger');
END;

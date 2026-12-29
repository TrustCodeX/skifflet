\set ON_ERROR_STOP on
BEGIN;
CREATE TABLE IF NOT EXISTS invoices (
    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    amount integer NOT NULL CHECK (amount > 0)
);
INSERT INTO invoices (amount) VALUES (100);
COMMIT;
COPY (SELECT count(*), sum(amount) FROM invoices)
    TO '/reports/balance.csv' WITH (FORMAT csv);
SELECT 'committed=' || sum(amount) FROM invoices;

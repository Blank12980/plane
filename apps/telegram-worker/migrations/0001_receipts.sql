CREATE TABLE IF NOT EXISTS receipts (
    id TEXT PRIMARY KEY,
    state TEXT NOT NULL CHECK (state IN ('pending','sent','dead')),
    lease_token TEXT NOT NULL,
    lease_until INTEGER NOT NULL,
    updated_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS receipts_updated ON receipts(updated_at);

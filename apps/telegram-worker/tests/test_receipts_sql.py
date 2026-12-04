from pathlib import Path
import sqlite3


SQL_PATH = Path(__file__).resolve().parent.parent / "migrations" / "0001_receipts.sql"

CLAIM_SQL = """
INSERT INTO receipts(id,state,lease_token,lease_until,updated_at)
VALUES (?,'pending',?,?,?)
ON CONFLICT(id) DO UPDATE SET lease_token=excluded.lease_token,
  lease_until=excluded.lease_until, updated_at=excluded.updated_at
WHERE receipts.state='pending' AND receipts.lease_until<=?
"""


def _setup_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(SQL_PATH.read_text(encoding="utf-8"))
    return conn


def test_lease_capture_contention_expiry_and_dedup():
    conn = _setup_db()
    now = 1_700_000_000_000
    lease_ms = 90_000

    # 1. First claim acquires pending lease
    cur = conn.execute(CLAIM_SQL, ("evt:1", "tok-1", now + lease_ms, now, now))
    assert cur.rowcount == 1

    # 2. Concurrent claim while lease is still active fails (changes == 0)
    cur2 = conn.execute(CLAIM_SQL, ("evt:1", "tok-2", now + 1000 + lease_ms, now + 1000, now + 1000))
    assert cur2.rowcount == 0

    # 3. Stale lease owner cannot overwrite after expiry/takeover
    expired = now + lease_ms + 1
    cur3 = conn.execute(CLAIM_SQL, ("evt:1", "tok-3", expired + lease_ms, expired, expired))
    assert cur3.rowcount == 1

    stale = conn.execute(
        "UPDATE receipts SET state='sent',lease_until=0,updated_at=? WHERE id=? AND lease_token=? AND state='pending'",
        (expired + 5, "evt:1", "tok-1"),
    )
    assert stale.rowcount == 0

    # 4. Current lease owner finalizes as sent
    done = conn.execute(
        "UPDATE receipts SET state='sent',lease_until=0,updated_at=? WHERE id=? AND lease_token=? AND state='pending'",
        (expired + 10, "evt:1", "tok-3"),
    )
    assert done.rowcount == 1

    # 5. Subsequent claim on 'sent' record cannot re-acquire lease
    cur4 = conn.execute(CLAIM_SQL, ("evt:1", "tok-4", expired + 500 + lease_ms, expired + 500, expired + 500))
    assert cur4.rowcount == 0
    row = conn.execute("SELECT state FROM receipts WHERE id=?", ("evt:1",)).fetchone()
    assert row == ("sent",)

    # 6. Check dead state constraint & dedup
    conn.execute(CLAIM_SQL, ("evt:2", "tok-5", now + lease_ms, now, now))
    conn.execute(
        "UPDATE receipts SET state='dead',lease_until=0,updated_at=? WHERE id=? AND lease_token=? AND state='pending'",
        (now + 20, "evt:2", "tok-5"),
    )
    cur5 = conn.execute(CLAIM_SQL, ("evt:2", "tok-6", now + 200_000, now + 150_000, now + 150_000))
    assert cur5.rowcount == 0

    # 7. Cleanup query preserves recent and deletes older than 14 days
    cutoff = now + 20 * 86_400_000
    conn.execute(
        "INSERT INTO receipts(id,state,lease_token,lease_until,updated_at) VALUES ('evt:recent','sent','t',0,?)",
        (cutoff + 1000,),
    )
    conn.execute(
        "DELETE FROM receipts WHERE id IN (SELECT id FROM receipts WHERE updated_at<? ORDER BY updated_at LIMIT 10000)",
        (cutoff,),
    )
    remaining = {r[0] for r in conn.execute("SELECT id FROM receipts").fetchall()}
    assert remaining == {"evt:recent"}


if __name__ == "__main__":
    test_lease_capture_contention_expiry_and_dedup()
    print("SQLite receipts lease & dedup tests passed.")

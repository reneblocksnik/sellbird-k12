"""Re-read companies whose contacts were stored as "named, no email".

After the address reader improves (protected links, new page layouts), people
stored with email_status 'none' may have an address now. Those rows hold
nothing but a name, so this deletes the unused ones (never drafted for) and
clears their companies' "contacts checked" mark; Find contacts then re-creates
them with whatever address the site publishes. Dry run by default.

    python scripts/requeue_unlisted.py            # show what would change
    python scripts/requeue_unlisted.py --apply
"""
import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sellbird.paths import PROJECT_ROOT  # noqa: E402


def main(apply: bool) -> int:
    db = sqlite3.connect(PROJECT_ROOT / "data" / "sellbird.db", timeout=30)
    db.row_factory = sqlite3.Row
    drafted = {r[0] for r in db.execute("SELECT prospect_id FROM outbox WHERE COALESCE(prospect_id, '') != ''")}
    for (blob,) in db.execute("SELECT prospect_ids_json FROM campaigns"):
        try:
            drafted.update(json.loads(blob or "[]"))
        except (ValueError, TypeError):
            pass
    rows = [r for r in db.execute(
        "SELECT id, company_id FROM prospects WHERE email_status = 'none' AND status = 'new'")
        if r["id"] not in drafted]
    companies = {r["company_id"] for r in rows if r["company_id"]}
    print(f"{len(rows)} unused 'named, no email' people at {len(companies)} companies")
    if not apply:
        print("Dry run. Add --apply to remove them and re-queue those companies.")
        return 0
    db.executemany("DELETE FROM prospects WHERE id = ?", [(r["id"],) for r in rows])
    db.executemany("UPDATE companies SET prospects_checked_at = NULL WHERE id = ?", [(c,) for c in companies])
    db.commit()
    print("Done. Run Find contacts (or Find for all) on People.")
    return 0


if __name__ == "__main__":
    sys.exit(main("--apply" in sys.argv[1:]))

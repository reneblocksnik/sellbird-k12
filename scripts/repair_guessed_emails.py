"""One-off repair: stop keeping guessed addresses.

Sellbird used to build an address from a pattern (first.last@school.org) when a
school's site did not print one. Those addresses are now never used. This clears
what was stored under the old rule so "Find contacts" can look again, and now
only keeps an address the school itself publishes.

    python scripts/repair_guessed_emails.py            # show what would change
    python scripts/repair_guessed_emails.py --apply    # do it
    python scripts/repair_guessed_emails.py --recheck  # also look again at every visited company

What it does, for people nobody has written to (status "new", in no campaign
and no outbox draft) that the contact step found on a school website:

- removes them when their address was only a guess or was rejected, and marks
  their companies "contacts not looked for yet", so Find contacts revisits them;
- relabels general inboxes read from a site's own pages (source company_inbox,
  status guess) as "published": they are real, printed addresses.

With --recheck (add --apply to do it) it also removes unused "named, no email"
contacts and re-queues every company the contact step has visited. Contacts
already stored are kept (a person is never added twice), so a revisit only adds
people the first pass missed, e.g. after the ranking of who to pick changed.

Safe to repeat. Back up data/sellbird.db first if you want to be able to undo it.
"""

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sellbird.paths import PROJECT_ROOT  # noqa: E402

UNUSED = """
    source = 'known_company_backfill' AND status = 'new'
    AND COALESCE(email_status, '') IN ('guess', 'invalid', '')
    AND id NOT IN (SELECT prospect_id FROM outbox WHERE COALESCE(prospect_id, '') != '')
"""


def main(apply: bool, recheck: bool = False) -> int:
    db = sqlite3.connect(PROJECT_ROOT / "data" / "sellbird.db", timeout=30)
    drafted = set()
    for (blob,) in db.execute("SELECT prospect_ids_json FROM campaigns"):
        try:
            drafted.update(json.loads(blob or "[]"))
        except (ValueError, TypeError):
            pass
    where = UNUSED.replace("IN ('guess', 'invalid', '')", "IN ('guess', 'invalid', '', 'none')") if recheck else UNUSED
    rows = db.execute(f"SELECT id, company_id FROM prospects WHERE {where}").fetchall()
    rows = [(pid, cid) for pid, cid in rows if pid not in drafted]
    inboxes = db.execute("SELECT COUNT(*) FROM prospects WHERE source = 'company_inbox' "
                         "AND email_status = 'guess'").fetchone()[0]
    companies = {cid for _, cid in rows if cid}
    if recheck:
        companies |= {cid for (cid,) in db.execute(
            "SELECT DISTINCT company_id FROM prospects WHERE source = 'known_company_backfill' "
            "AND COALESCE(company_id, '') != ''")}
    print(f"{len(rows):6d} guessed or rejected contacts to remove")
    print(f"{len(companies):6d} companies to look at again")
    print(f"{inboxes:6d} general inboxes to relabel as published")
    if not apply:
        print("Dry run. Add --apply to change them.")
        return 0
    db.executemany("DELETE FROM prospects WHERE id = ?", [(pid,) for pid, _ in rows])
    db.executemany("UPDATE companies SET prospects_checked_at = NULL WHERE id = ?",
                   [(cid,) for cid in companies])
    db.execute("UPDATE prospects SET email_status = 'published' WHERE source = 'company_inbox' "
               "AND email_status = 'guess'")
    db.commit()
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main("--apply" in sys.argv[1:], "--recheck" in sys.argv[1:]))

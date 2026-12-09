"""One-off cleanup: remove stored "people" that are page headings, not people.

The contact step used to read headings and menu items ("District Profile",
"Finance Fridays", "Superintendent's Vlog") as people. It now rejects them as
it goes (names made of page words, titles that are links, reports, boards or
committees, and anything on your `icp.exclude` list). This applies the same
rules to people already stored.

    python scripts/remove_stray_people.py            # list who would be removed
    python scripts/remove_stray_people.py --apply    # remove them

Only people nobody has written to (status "new", in no campaign and no outbox
draft) are touched. Their companies are marked "contacts not looked for yet",
so Find contacts revisits them. Safe to repeat. Back up data/sellbird.db first
if you want to be able to undo it.
"""

import json
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sellbird.collectors import people  # noqa: E402
from sellbird.config import load_config  # noqa: E402
from sellbird.paths import PROJECT_ROOT  # noqa: E402


def stray(row, exclude) -> bool:
    first, last, title, company = (row[k] or "" for k in ("first_name", "last_name", "title", "company"))
    if not (first and last):
        return False                         # a company inbox has no name to judge
    if people.split_person_name(f"{first} {last}") is None:
        return True                          # the name is made of page words
    if not people.counts_from_page(row["source_url"] or "", title):
        return True                          # a trustee's day job on a board page
    return people.is_stray_title(title) or people.matches_exclusion(
        f"{first} {last} | {title} | {company}", exclude)


def main(apply: bool) -> int:
    exclude = list(getattr(load_config().icp, "exclude", []) or [])
    db = sqlite3.connect(PROJECT_ROOT / "data" / "sellbird.db", timeout=30)
    db.row_factory = sqlite3.Row
    drafted = {r[0] for r in db.execute("SELECT prospect_id FROM outbox WHERE COALESCE(prospect_id, '') != ''")}
    for (blob,) in db.execute("SELECT prospect_ids_json FROM campaigns"):
        try:
            drafted.update(json.loads(blob or "[]"))
        except (ValueError, TypeError):
            pass
    rows = [r for r in db.execute(
        "SELECT id, company_id, first_name, last_name, title, company, source_url FROM prospects WHERE status = 'new'")
        if r["id"] not in drafted and stray(r, exclude)]
    for r in rows:
        print(f"  {r['first_name']} {r['last_name']} | {r['title']} | {r['company']}")
    print(f"{len(rows)} stray people")
    if not apply:
        print("Dry run. Add --apply to remove them.")
        return 0
    db.executemany("DELETE FROM prospects WHERE id = ?", [(r["id"],) for r in rows])
    db.executemany("UPDATE companies SET prospects_checked_at = NULL WHERE id = ?",
                   [(r["company_id"],) for r in rows if r["company_id"]])
    db.commit()
    print("Done.")
    return 0


if __name__ == "__main__":
    sys.exit(main("--apply" in sys.argv[1:]))

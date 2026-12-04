"""One-off repair: give NCES-discovered schools an industry the fit score recognises.

The US schools source first stored a description ("K-12 private school, 447
students") as each company's industry. The fit score's sector match compares
the industry with icp.industries, so no school ever earned the sector points
that web-search results got for free. The source now stores the search phrase
(an icp.industries entry); this rewrites the rows stored before that.

    python scripts/repair_nces_industry.py            # show what would change
    python scripts/repair_nces_industry.py --apply    # do it

Safe to repeat. Only companies from discover:nces whose industry still starts
with the old description are touched. Public districts take the first
icp.industries entry containing "public"; private schools the first containing
"private". Back up data/sellbird.db first if you want to be able to undo it.
"""

import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from sellbird.config import load_config  # noqa: E402
from sellbird.paths import PROJECT_ROOT  # noqa: E402

OLD = {"K-12 public school district,%": "public", "K-12 private school,%": "private"}


def main(apply: bool) -> int:
    industries = list(load_config().icp.industries)
    targets = {}
    for pattern, word in OLD.items():
        match = next((i for i in industries if word in i.lower()), "")
        if not match:
            print(f"No icp.industries entry contains {word!r}: leaving those rows alone.")
        targets[pattern] = match

    db = sqlite3.connect(PROJECT_ROOT / "data" / "sellbird.db", timeout=30)
    total = 0
    for pattern, new in targets.items():
        if not new:
            continue
        n = db.execute("SELECT COUNT(*) FROM companies WHERE source = 'discover:nces' "
                       "AND industry LIKE ?", (pattern,)).fetchone()[0]
        print(f"{n:6d} companies {pattern!r:34} -> {new!r}")
        total += n
        if apply and n:
            db.execute("UPDATE companies SET industry = ? WHERE source = 'discover:nces' "
                       "AND industry LIKE ?", (new, pattern))
    if apply:
        db.commit()
        print(f"Updated {total} companies.")
    else:
        print("Dry run. Add --apply to change them.")
    db.close()
    return 0


if __name__ == "__main__":
    sys.exit(main("--apply" in sys.argv[1:]))

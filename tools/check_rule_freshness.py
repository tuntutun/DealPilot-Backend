#!/usr/bin/env python3
"""Read-only rule maintenance check; never renew dates without source review."""
import argparse
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'app/src/main/python'))
from offer_rule_retrieval import freshness


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--date', help='YYYY-MM-DD; fixed date for offline replay')
    args = parser.parse_args(argv)
    on = args.date or datetime.now(timezone(timedelta(hours=8))).date().isoformat()
    rows = freshness(on)
    print(json.dumps({'checked_on': on, 'rules': rows,
                      'expired': sum(r['status'] == 'expired' for r in rows),
                      'due_soon': sum(r['status'] == 'due_soon' for r in rows)}, ensure_ascii=False))
    if not rows:
        print('::error::No reviewed offer rules are available.')
    for row in rows:
        if row['status'] != 'current':
            level = 'error' if row['status'] == 'expired' else 'warning'
            print('::%s::%s review deadline %s (%s days remaining); recheck official source before renewal.' %
                  (level, row['id'], row['review_until'], row['days_remaining']))
    return 1 if not rows or any(r['status'] == 'expired' for r in rows) else 0


if __name__ == '__main__':
    raise SystemExit(main())

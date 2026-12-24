"""Change a company's plan (Free, Pro or Max) until payments exist.

    python scripts/set_plan.py --list                     # every company and its plan
    python scripts/set_plan.py acme pro                   # by namespace (case-insensitive)
    python scripts/set_plan.py 3f2b...-uuid max           # or by company_id

The new limits apply to the next request. A downgrade deletes nothing: only new questions, uploads
or invitations beyond the new limits are refused. Limits are defined in app/plans.py.
"""
import argparse
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from app.database.crud.plan_crud import list_company_plans, set_company_plan  # noqa: E402
from app.plans import PLANS  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("company", nargs="?", help="the company's namespace or company_id")
    parser.add_argument("plan", nargs="?", choices=sorted(PLANS), help="the new plan")
    parser.add_argument("--list", action="store_true", help="list every company and its plan")
    args = parser.parse_args(argv)

    if args.list:
        for row in list_company_plans():
            print(f"{row['plan']:<5} {row['namespace'] or '-':<24} {row['company_name']}  ({row['company_id']})")
        return 0
    if not args.company or not args.plan:
        parser.error("give a company and a plan, or --list")

    changed = set_company_plan(args.company, args.plan)
    if changed is None:
        print(f"No single company matches {args.company!r}. Use --list to see them.", file=sys.stderr)
        return 1
    print(f"{changed['company_name']} ({changed['namespace']}): {changed['old_plan']} -> {changed['plan']}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

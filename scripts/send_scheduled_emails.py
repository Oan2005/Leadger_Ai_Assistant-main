"""Send the scheduled emails that are due now, or preview a company's weekly report.

    python scripts/send_scheduled_emails.py                       # one pass: send what's due now
    python scripts/send_scheduled_emails.py --preview acme        # write this week's report to HTML files; sends nothing

The app already does a pass every 10 minutes while it runs (app/notifications/runner.py). Run this
from a cron job instead on a host that stops idle apps; claims in the database keep the two from
ever sending an email twice. --preview takes a namespace or company_id and writes the report as an
administrator would get it, in English and Arabic.
"""
import argparse
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from dotenv import load_dotenv  # noqa: E402

load_dotenv()

from app.database.crud import notifications_crud  # noqa: E402
from app.database.crud.plan_crud import list_company_plans  # noqa: E402
from app.features.invitation.routes import APP_BASE_URL  # noqa: E402
from app.notifications import emails, runner, schedule  # noqa: E402
from app.notifications.report import build_weekly_report  # noqa: E402


def preview(company_ref: str, out_dir: Path) -> int:
    ref = company_ref.strip().lower()
    matches = [c for c in list_company_plans() if ref in (str(c["company_id"]).lower(), (c["namespace"] or "").lower())]
    if len(matches) != 1:
        print(f"No single company matches {company_ref!r}. See: python scripts/set_plan.py --list", file=sys.stderr)
        return 1
    company = notifications_crud.get_company(matches[0]["company_id"])
    tz = schedule.zone(company["timezone"])
    report = build_weekly_report(company, schedule.local_today(datetime.now(timezone.utc), tz), tz)
    out_dir.mkdir(parents=True, exist_ok=True)
    for lang in ("en", "ar"):
        email = emails.render_weekly_report(report, {"role": "admin", "language": lang}, APP_BASE_URL)
        path = out_dir / f"weekly-report-{matches[0]['namespace'] or company['company_id']}-{lang}.html"
        path.write_text(email.html, encoding="utf-8")
        print(f"{path}  ({email.subject})")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--preview", metavar="COMPANY", help="write this week's report for COMPANY instead of sending")
    parser.add_argument("--out", type=Path, default=Path("."), help="folder for --preview files (default: here)")
    args = parser.parse_args(argv)

    if args.preview:
        return preview(args.preview, args.out)
    results = runner.run_due()
    if not results:
        print("Nothing due.")
    for company_id, kinds in results.items():
        for kind, status in kinds.items():
            print(f"{company_id}  {kind}: {status}")
    return 1 if any(status == "failed" for kinds in results.values() for status in kinds.values()) else 0


if __name__ == "__main__":
    sys.exit(main())

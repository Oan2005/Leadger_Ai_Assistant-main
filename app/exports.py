"""CSV files for download: UTF-8 with a byte-order mark (so Excel shows Arabic correctly), CRLF line
ends, dates in UTC, and text that a spreadsheet would run as a formula made inert."""
import csv
import io
from datetime import date, datetime, timezone

from fastapi import Response

# OWASP "CSV injection": a cell starting with one of these is a formula in Excel and Sheets.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def cell(value) -> str:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, datetime):
        if value.tzinfo is not None:
            value = value.astimezone(timezone.utc)
        return value.strftime("%Y-%m-%d %H:%M")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, float):
        return f"{value:.2f}"
    text = str(value)
    return "'" + text if text.startswith(_FORMULA_START) else text


def csv_bytes(header: list[str], rows) -> bytes:
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(header)
    for row in rows:
        writer.writerow([cell(v) for v in row])
    return ("\ufeff" + buffer.getvalue()).encode("utf-8")


def csv_response(name: str, header: list[str], rows, today: date | None = None) -> Response:
    """``name`` becomes leadger-<name>-<YYYY-MM-DD>.csv."""
    stamp = (today or datetime.now(timezone.utc).date()).isoformat()
    return Response(
        content=csv_bytes(header, rows),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="leadger-{name}-{stamp}.csv"',
            # Employee questions and names: never kept by a shared cache.
            "Cache-Control": "no-store",
        },
    )

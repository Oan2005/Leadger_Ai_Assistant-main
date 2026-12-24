"""The scheduled emails as HTML (inline styles and tables, which is what email clients render) plus a
plain-text version, in English or Arabic (right to left).

Everything that comes from people or documents (company and file names, questions) is escaped.
"""
import html
from dataclasses import dataclass
from datetime import date, datetime
from email.message import EmailMessage
from email.utils import formataddr

from app.notifications import texts
from app.notifications.report import WeeklyReport
from app.notifications.texts import plural, text

FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif"
SERIF = "Georgia,'Times New Roman',serif"
INK, INK_2, INK_3 = "#1b2440", "#4a5168", "#767c8f"
LINE, LINE_SOFT, BACKGROUND = "#e7e4dc", "#f0ede6", "#f4f2ed"
PRIMARY, BAR, BAR_TRACK = "#1f2a44", "#6266a8", "#ecebf5"
DANGER, WARNING = "#b0412b", "#94560a"


@dataclass(frozen=True)
class Email:
    subject: str
    html: str
    text: str


def e(value) -> str:
    return html.escape(str(value), quote=True)


def iso(value) -> str:
    """Isolates text whose direction may differ from the email's (an English company name or question
    in an Arabic email, or the reverse), so it can't reorder what's around it: without this, the "14"
    in "Cedarline · 14 ديسمبر" is drawn as part of the English name."""
    return f"\u2068{value}\u2069"


class _Layout:
    """Direction-aware pieces shared by both emails."""

    def __init__(self, lang: str):
        self.lang = texts.language(lang)
        self.rtl = self.lang == "ar"
        self.dir = "rtl" if self.rtl else "ltr"
        self.start = "right" if self.rtl else "left"
        self.end = "left" if self.rtl else "right"
        self.arrow = "←" if self.rtl else "→"
        # Georgia has no Arabic letters; Arabic headings use the sans-serif stack.
        self.heading_font = FONT if self.rtl else SERIF

    def link(self, label: str, url: str) -> str:
        return (f'<p style="margin:14px 0 0;font:600 13.5px/1.4 {FONT}">'
                f'<a href="{e(url)}" style="color:{PRIMARY};text-decoration:underline">{e(label)} {self.arrow}</a></p>')

    def section(self, title: str, body: str, link: str = "") -> str:
        return (f'<tr><td style="padding:22px 32px 0;text-align:{self.start}">'
                f'<div style="border-top:1px solid {LINE};padding-top:20px">'
                f'<h2 style="margin:0 0 12px;font:600 15px/1.4 {FONT};color:{INK}">{e(title)}</h2>'
                f'{body}{link}</div></td></tr>')

    def paragraph(self, content: str, color: str = INK_2, size: str = "14px") -> str:
        return f'<p style="margin:0;font:{size}/1.55 {FONT};color:{color}">{content}</p>'

    def page(self, *, subject: str, preheader: str, title: str, subtitle: str, rows: list[str],
             button: tuple[str, str], note: str, footer: str) -> str:
        label, url = button
        note_row = (f'<tr><td style="padding:18px 32px 0;text-align:{self.start};'
                    f'font:12.5px/1.5 {FONT};color:{INK_3}">{e(note)}</td></tr>') if note else ""
        return f"""<!DOCTYPE html>
<html lang="{self.lang}" dir="{self.dir}">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light"><title>{e(subject)}</title></head>
<body style="margin:0;padding:0;background:{BACKGROUND}">
<div style="display:none;max-height:0;overflow:hidden;opacity:0;color:{BACKGROUND}">{e(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:{BACKGROUND}" dir="{self.dir}">
<tr><td align="center" style="padding:28px 12px">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" dir="{self.dir}"
       style="max-width:600px;background:#ffffff;border:1px solid {LINE};border-radius:12px;border-collapse:separate">
<tr><td style="padding:30px 32px 4px;text-align:{self.start}">
<div style="font:700 12px/1 {FONT};letter-spacing:0.14em;color:{INK_3}" dir="ltr">LEADGER</div>
<h1 style="margin:12px 0 6px;font:600 26px/1.25 {self.heading_font};color:{INK}">{e(title)}</h1>
<div style="font:14px/1.5 {FONT};color:{INK_2}">{subtitle}</div>
</td></tr>
{''.join(rows)}
<tr><td style="padding:28px 32px 4px;text-align:{self.start}">
<a href="{e(url)}" style="display:inline-block;padding:12px 22px;background:{PRIMARY};color:#ffffff;text-decoration:none;border-radius:8px;font:600 14px/1 {FONT}">{e(label)}</a>
</td></tr>
{note_row}
<tr><td style="padding:0 0 28px"></td></tr>
</table>
<p style="max-width:560px;margin:16px auto 0;font:12px/1.6 {FONT};color:{INK_3};text-align:center" dir="{self.dir}">{footer}</p>
</td></tr></table>
</body></html>"""


def _url(base_url: str, path: str) -> str:
    return f"{base_url.rstrip('/')}{path}"


def _footer(key: str, lang: str, base_url: str, company: str, role: str | None = None) -> tuple[str, str]:
    """The unsubscribe line as HTML (the profile is a link) and as text."""
    profile_url = _url(base_url, "/profile#notifications")
    profile = text("profile", lang)
    values = {"company": iso(company)}
    if role is not None:
        values["role"] = text("role.admin" if role == "admin" else "role.hr", lang)
    as_html = text(key, lang, **{k: e(v) for k, v in values.items()},
                   profile=f'<a href="{e(profile_url)}" style="color:{INK_3};text-decoration:underline">{e(profile)}</a>')
    as_text = text(key, lang, **values, profile=f"{profile} ({profile_url})")
    return as_html, as_text


def _change(questions: int, previous: int, lang: str) -> str:
    if previous == 0:
        return text("change.new", lang) if questions else ""
    pct = round((questions - previous) / previous * 100)
    if pct == 0:
        return text("change.same", lang)
    return text("change.up" if pct > 0 else "change.down", lang, pct=abs(pct))


def _as_day(value: datetime | date) -> date:
    return value.date() if isinstance(value, datetime) else value


# -- weekly report ------------------------------------------------------------------------------

def render_weekly_report(report: WeeklyReport, person: dict, base_url: str) -> Email:
    """``person`` is a recipients() row: its role decides whether documents are listed, its
    language the wording."""
    lang = texts.language(person.get("language"))
    layout = _Layout(lang)
    show_documents = person.get("role") == "admin" and bool(report.documents)
    period = texts.period(report.first_day, report.last_day, lang)
    subject = text("weekly.subject", lang, company=report.company_name, period=period)
    preheader = text("weekly.preheader", lang, questions=report.questions, gaps=report.gap_topics,
                     requests=report.open_requests)
    lines = [text("weekly.title", lang), f"{iso(report.company_name)} · {period}", ""]
    rows: list[str] = []

    # Numbers
    change = _change(report.questions, report.previous_questions, lang)
    if report.questions:
        cells = [(text("kpi.questions", lang), report.questions, change), (text("kpi.people", lang), report.people, ""),
                 (text("kpi.unresolved", lang), report.unresolved, ""), (text("kpi.hr_review", lang), report.hr_review, "")]
        rows.append(f'<tr><td style="padding:22px 32px 0">{_kpi_grid(cells, layout)}</td></tr>')
        for label, value, sub in cells:
            lines.append(f"{label}: {value}" + (f" ({sub})" if sub else ""))
    else:
        rows.append(f'<tr><td style="padding:22px 32px 0;text-align:{layout.start}">'
                    f'{layout.paragraph(e(text("weekly.quiet", lang)))}</td></tr>')
        lines.append(text("weekly.quiet", lang))

    # Topics
    if report.topics:
        rows.append(layout.section(text("topics.title", lang), _topic_bars(report.topics, layout)))
        lines += ["", text("topics.title", lang)]
        lines += [f"- {texts.topic(t['topic'], lang, 'other_topics')}: {t['questions']}" for t in report.topics]

    # Missing policies
    gaps_url = _url(base_url, "/policy-gaps")
    if report.gaps:
        body = layout.paragraph(e(text("gaps.intro", lang)), INK_3, "13.5px") + "".join(
            _gap(g, layout) for g in report.gaps)
        rows.append(layout.section(text("gaps.title", lang), body, layout.link(text("gaps.link", lang), gaps_url)))
        lines += ["", text("gaps.title", lang)]
        for g in report.gaps:
            lines.append(f"- {texts.topic(g['topic'], lang)}: {plural('gaps.count', g['questions'], lang)}")
            if g["example"]:
                lines.append(f"  {text('gaps.example', lang, question=iso(g['example']))}")
        lines.append(f"{text('gaps.link', lang)}: {gaps_url}")
    elif report.questions:
        rows.append(layout.section(text("gaps.title", lang), layout.paragraph(e(text("gaps.none", lang)))))
        lines += ["", text("gaps.title", lang), text("gaps.none", lang)]

    # HR inbox
    inbox_url = _url(base_url, "/hr-inbox")
    if report.open_requests:
        waiting = plural("inbox.waiting", report.open_requests, lang,
                         date=texts.day(_as_day(report.oldest_open_request), lang))
        rows.append(layout.section(text("inbox.title", lang), layout.paragraph(e(waiting)),
                                   layout.link(text("inbox.link", lang), inbox_url)))
        lines += ["", text("inbox.title", lang), waiting, f"{text('inbox.link', lang)}: {inbox_url}"]
    else:
        rows.append(layout.section(text("inbox.title", lang), layout.paragraph(e(text("inbox.none", lang)))))
        lines += ["", text("inbox.title", lang), text("inbox.none", lang)]

    # Documents due for review (admins manage documents)
    if show_documents:
        documents_url = _url(base_url, "/documents")
        body = "".join(_document_row(d, report.today, layout) for d in report.documents)
        if report.more_documents:
            body += layout.paragraph(e(plural("docs.more", report.more_documents, lang)), INK_3, "13px")
        rows.append(layout.section(text("docs.title", lang), body, layout.link(text("docs.link", lang), documents_url)))
        lines += ["", text("docs.title", lang)]
        lines += [f"- {d['filename']}: {_review_status(d['review_by'], report.today, lang)[0]}" for d in report.documents]
        if report.more_documents:
            lines.append(plural("docs.more", report.more_documents, lang))
        lines.append(f"{text('docs.link', lang)}: {documents_url}")

    footer_html, footer_text = _footer("weekly.footer", lang, base_url, report.company_name, person.get("role"))
    overview_url = _url(base_url, "/overview")
    lines += ["", f"{text('weekly.button', lang)}: {overview_url}", "", text("weekly.note", lang), "", footer_text]
    page = layout.page(
        subject=subject, preheader=preheader, title=text("weekly.title", lang),
        subtitle=f"{e(iso(report.company_name))} · {e(period)}", rows=rows,
        button=(text("weekly.button", lang), overview_url),
        note=text("weekly.note", lang) if report.questions else "", footer=footer_html,
    )
    return Email(subject, page, "\n".join(lines) + "\n")


def _kpi_grid(cells: list[tuple[str, int, str]], layout: _Layout) -> str:
    def cell(label, value, sub, padding_side):
        sub_html = f'<div style="margin-top:4px;font:12.5px/1.4 {FONT};color:{INK_3}">{e(sub)}</div>' if sub else ""
        return (f'<td width="50%" valign="top" style="padding-bottom:12px;padding-{padding_side}:6px">'
                f'<div style="border:1px solid {LINE};border-radius:10px;padding:14px 16px;text-align:{layout.start}">'
                f'<div style="font:13px/1.4 {FONT};color:{INK_3}">{e(label)}</div>'
                f'<div style="margin-top:6px;font:600 26px/1.1 {layout.heading_font};color:{INK}">{value:,}</div>'
                f'{sub_html}</div></td>')

    rows = []
    for i in range(0, len(cells), 2):
        pair = cells[i:i + 2]
        # The inner sides get the gap: the first column's end, the second's start.
        rows.append("<tr>" + cell(*pair[0], layout.end) + (cell(*pair[1], layout.start) if len(pair) > 1 else "<td></td>") + "</tr>")
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(rows)}</table>'


def _topic_bars(topics: list[dict], layout: _Layout) -> str:
    top = max(t["questions"] for t in topics) or 1
    rows = []
    for t in topics:
        width = max(3, round(t["questions"] / top * 100))
        rows.append(
            f'<tr><td style="padding:6px 0 4px;font:14px/1.4 {FONT};color:{INK_2};text-align:{layout.start}">'
            f'{e(texts.topic(t["topic"], layout.lang))}</td>'
            f'<td style="padding:6px 0 4px;font:600 14px/1.4 {FONT};color:{INK};text-align:{layout.end};white-space:nowrap">'
            f'{t["questions"]:,}</td></tr>'
            f'<tr><td colspan="2" style="padding:0 0 6px"><div style="height:6px;background:{BAR_TRACK};border-radius:3px">'
            f'<div style="height:6px;width:{width}%;background:{BAR};border-radius:3px"></div></div></td></tr>'
        )
    return f'<table role="presentation" width="100%" cellpadding="0" cellspacing="0">{"".join(rows)}</table>'


def _gap(gap: dict, layout: _Layout) -> str:
    example = ""
    if gap["example"]:
        example = (f'<div dir="auto" style="margin-top:4px;font:13.5px/1.5 {FONT};color:{INK_2}">'
                   f'{e(text("gaps.example", layout.lang, question=iso(gap["example"])))}</div>')
    return (f'<div style="margin-top:12px;padding-top:12px;border-top:1px solid {LINE_SOFT}">'
            f'<div style="font:600 14px/1.4 {FONT};color:{INK}">{e(texts.topic(gap["topic"], layout.lang))}</div>'
            f'<div style="font:13px/1.4 {FONT};color:{INK_3}">{e(plural("gaps.count", gap["questions"], layout.lang))}</div>'
            f'{example}</div>')


def _review_status(review_by: date, today: date, lang: str) -> tuple[str, str]:
    """(wording, colour) for a document's review date."""
    if review_by <= today:
        return text("docs.overdue", lang, date=texts.day(review_by, lang, year=True)), DANGER
    return text("docs.due", lang, date=texts.day(review_by, lang, year=True)), WARNING


def _document_row(document: dict, today: date, layout: _Layout) -> str:
    status, colour = _review_status(document["review_by"], today, layout.lang)
    return (f'<div style="padding:8px 0;border-top:1px solid {LINE_SOFT}">'
            f'<div dir="auto" style="font:600 14px/1.4 {FONT};color:{INK};word-break:break-word;text-align:{layout.start}">'
            f'{e(document["filename"])}</div>'
            f'<div style="font:13px/1.4 {FONT};color:{colour}">{e(status)}</div></div>')


# -- review reminders ---------------------------------------------------------------------------

def render_review_reminder(company_name: str, notices: list[tuple[dict, str]], person: dict, base_url: str,
                           within_days: int) -> Email:
    """``notices`` pairs each document ({filename, review_by}) with "overdue" or "due_soon"."""
    lang = texts.language(person.get("language"))
    layout = _Layout(lang)
    subject = plural("review.subject", len(notices), lang, company=company_name)
    intro = text("review.intro", lang, days=within_days)
    rows = [f'<tr><td style="padding:18px 32px 0;text-align:{layout.start}">{layout.paragraph(e(intro))}</td></tr>']
    lines = [text("review.title", lang), company_name, "", intro]
    for stage, colour in (("overdue", DANGER), ("due_soon", WARNING)):
        group = [d for d, s in notices if s == stage]
        if not group:
            continue
        body = "".join(
            f'<div style="padding:8px 0;border-top:1px solid {LINE_SOFT}">'
            f'<div dir="auto" style="font:600 14px/1.4 {FONT};color:{INK};word-break:break-word;text-align:{layout.start}">{e(d["filename"])}</div>'
            f'<div style="font:13px/1.4 {FONT};color:{colour}">'
            f'{e(text("review.row", lang, date=texts.day(d["review_by"], lang, year=True)))}</div></div>'
            for d in group
        )
        rows.append(layout.section(text(f"review.{stage}", lang), body))
        lines += ["", text(f"review.{stage}", lang)]
        lines += [f"- {d['filename']}: {text('review.row', lang, date=texts.day(d['review_by'], lang, year=True))}" for d in group]
    rows.append(f'<tr><td style="padding:20px 32px 0;text-align:{layout.start}">'
                f'{layout.paragraph(e(text("review.outro", lang)))}</td></tr>')
    documents_url = _url(base_url, "/documents")
    footer_html, footer_text = _footer("review.footer", lang, base_url, company_name)
    lines += ["", text("review.outro", lang), f"{text('review.button', lang)}: {documents_url}", "", footer_text]
    page = layout.page(
        subject=subject, preheader=text("review.preheader", lang), title=text("review.title", lang),
        subtitle=e(company_name), rows=rows, button=(text("review.button", lang), documents_url), note="",
        footer=footer_html,
    )
    return Email(subject, page, "\n".join(lines) + "\n")


def build_message(recipient: str, email: Email, sender: str | None) -> EmailMessage:
    msg = EmailMessage()
    msg["Subject"] = email.subject
    # sender is unset only when email isn't configured; deliver_email() then reports that.
    msg["From"] = formataddr(("Leadger", sender or ""))
    msg["To"] = recipient
    # Tells mail servers and auto-responders this was sent automatically (no vacation replies).
    msg["Auto-Submitted"] = "auto-generated"
    msg.set_content(email.text)
    msg.add_alternative(email.html, subtype="html")
    return msg

"""
Subscription plans: the one place their limits are defined.

A company's plan is ``companies.plan`` (migration 008). Changing a plan is done with
``python scripts/set_plan.py`` until payments exist.

  * questions_per_day: answered questions per company per UTC day (app/usage_limits.py).
    Greetings and the "no relevant documents" reply don't count, and a failed answer is refunded.
  * chunks: indexed document passages in the company's knowledge base (checked on upload).
  * members: people in the workspace plus pending invitations; None is unlimited.
  * features: what the plan unlocks beyond the limits (FEATURES below), checked by
    app/usage_limits.ensure_feature().

A downgrade never deletes anything: what the company already has keeps working, and only new
questions, uploads or invitations beyond the new limits are refused.
"""
from dataclasses import asdict, dataclass


# Features a plan can unlock.
POLICY_GAPS = "policy_gaps"  # missing-policy suggestions (app/routes/policy_gaps_route.py)
EXPORTS = "exports"          # CSV exports and the printable PDF report (app/routes/exports_route.py)
WEEKLY_REPORT = "weekly_report"        # weekly HR report email (app/notifications/)
REVIEW_REMINDERS = "review_reminders"  # document review dates and reminder emails (app/notifications/)
APPROVED_ANSWERS = "approved_answers"  # HR's answers the assistant reuses (app/RAG/approved_answers.py)
# Departments, and documents only some of them can see (app/routes/departments_route.py). The
# restrictions are enforced on every plan, so a downgrade never opens a document to everyone; only
# setting them up needs this feature.
DEPARTMENT_DOCUMENTS = "department_documents"
# The audit log page (app/routes/audit_route.py). Entries are recorded on every plan.
AUDIT_LOG = "audit_log"
# Signing in with Google or Microsoft, joining by email domain, and requiring it (app/auth/sso.py).
# On a plan without it, "require" stops applying, so a downgrade never locks anyone out.
SSO = "sso"
# Asking the assistant from Slack (app/chat_apps/slack.py).
SLACK = "slack"
FEATURES = (POLICY_GAPS, EXPORTS, WEEKLY_REPORT, REVIEW_REMINDERS, APPROVED_ANSWERS, DEPARTMENT_DOCUMENTS,
            AUDIT_LOG, SSO, SLACK)

_PRO_FEATURES = frozenset({POLICY_GAPS, EXPORTS, WEEKLY_REPORT, REVIEW_REMINDERS, APPROVED_ANSWERS})
_MAX_FEATURES = _PRO_FEATURES | {DEPARTMENT_DOCUMENTS, AUDIT_LOG, SSO, SLACK}


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    questions_per_day: int
    chunks: int
    members: int | None
    features: frozenset[str] = frozenset()

    def has(self, feature: str) -> bool:
        return feature in self.features


PLANS: dict[str, Plan] = {
    "free": Plan("free", "Free", questions_per_day=30, chunks=1_000, members=10),
    "pro": Plan("pro", "Pro", questions_per_day=500, chunks=10_000, members=100, features=_PRO_FEATURES),
    "max": Plan("max", "Max", questions_per_day=3_000, chunks=50_000, members=None, features=_MAX_FEATURES),
}

# New companies start here (the column default in migration 008 must match).
DEFAULT_PLAN = "free"


def get_plan(key: str | None) -> Plan:
    """The plan for a ``companies.plan`` value. The database only allows known keys; anything else
    (a row read before migration 008, say) gets the default plan rather than no limits at all."""
    return PLANS.get(str(key or "").lower(), PLANS[DEFAULT_PLAN])


def plan_summary(plan: Plan) -> dict:
    """A plan as JSON: its limits, and its features as a list in FEATURES order."""
    return {**asdict(plan), "features": [f for f in FEATURES if plan.has(f)]}


def plan_catalogue() -> list[dict]:
    """Every plan's limits, cheapest first, for the usage page's comparison table."""
    return [plan_summary(plan) for plan in PLANS.values()]

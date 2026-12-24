"""
Subscription plans: the one place their limits are defined.

A company's plan is ``companies.plan`` (migration 008). Changing a plan is done with
``python scripts/set_plan.py`` until payments exist.

  * questions_per_day: answered questions per company per UTC day (app/usage_limits.py).
    Greetings and the "no relevant documents" reply don't count, and a failed answer is refunded.
  * chunks: indexed document passages in the company's knowledge base (checked on upload).
  * members: people in the workspace plus pending invitations; None is unlimited.

A downgrade never deletes anything: what the company already has keeps working, and only new
questions, uploads or invitations beyond the new limits are refused.
"""
from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Plan:
    key: str
    name: str
    questions_per_day: int
    chunks: int
    members: int | None


PLANS: dict[str, Plan] = {
    "free": Plan("free", "Free", questions_per_day=30, chunks=1_000, members=10),
    "pro": Plan("pro", "Pro", questions_per_day=500, chunks=10_000, members=100),
    "max": Plan("max", "Max", questions_per_day=3_000, chunks=50_000, members=None),
}

# New companies start here (the column default in migration 008 must match).
DEFAULT_PLAN = "free"


def get_plan(key: str | None) -> Plan:
    """The plan for a ``companies.plan`` value. The database only allows known keys; anything else
    (a row read before migration 008, say) gets the default plan rather than no limits at all."""
    return PLANS.get(str(key or "").lower(), PLANS[DEFAULT_PLAN])


def plan_catalogue() -> list[dict]:
    """Every plan's limits, cheapest first, for the usage page's comparison table."""
    return [asdict(plan) for plan in PLANS.values()]

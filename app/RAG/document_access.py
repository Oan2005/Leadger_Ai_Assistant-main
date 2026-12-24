"""
document_access
===============

Which of the company's documents a person's questions may be answered from (department documents,
migration 012).

Admins and HR see every document. An employee only searches the ready documents the database says
they may see: those not restricted, and those restricted to a department they are in. It is an
allow-list on purpose. Chunks are stored in Pinecone before their document's record is written
(app/routes/Admin_document_operations.py), so a list of hidden documents would miss a restricted
upload for a moment; chunks without a ready record are never shown to employees this way.

The answer cache needs nothing extra: an entry is only reused when the question retrieved exactly
the same chunks (response_cache.context_fp), and an employee's search can only return chunks they
may see.
"""
from dataclasses import dataclass

from app.database.crud import departments_crud

# Pinecone allows at most this many values in one $in / $nin filter.
MAX_FILTER_VALUES = 10_000

_SEES_EVERYTHING = frozenset({"admin", "hr"})


class AccessUnavailable(Exception):
    """The person's access couldn't be read; they get no documents rather than all of them."""


@dataclass(frozen=True)
class DocumentAccess:
    """The ids of the company's ready documents the person may see, and of its restricted ones they
    may not (used only when the first list is too long for one Pinecone filter)."""
    visible: frozenset[str]
    hidden: frozenset[str]

    def allows(self, document_id) -> bool:
        return str(document_id) in self.visible


def sees_everything(role) -> bool:
    """Admins and HR. Any other role, including one the app doesn't know, is treated as an employee."""
    return str(role or "").strip().lower() in _SEES_EVERYTHING


def for_person(company_id: str, user_id: str, role) -> DocumentAccess | None:
    """None for admins and HR (no restriction). Raises AccessUnavailable when it can't be read."""
    if sees_everything(role):
        return None
    try:
        visible, hidden = departments_crud.document_access(str(company_id), str(user_id))
    except Exception as e:
        raise AccessUnavailable() from e
    return DocumentAccess(frozenset(visible), frozenset(hidden))


def pinecone_filter(access: DocumentAccess) -> dict:
    """The Pinecone metadata filter that keeps the search to ``access``. Raises AccessUnavailable in
    the (theoretical) case that neither list fits in one filter."""
    if len(access.visible) <= MAX_FILTER_VALUES:
        return {"document_id": {"$in": sorted(access.visible)}}
    # Over 10,000 visible documents: exclude the hidden ones instead. Results are still checked
    # against the visible list afterwards (query.pinecone_query).
    if len(access.hidden) <= MAX_FILTER_VALUES:
        return {"document_id": {"$nin": sorted(access.hidden)}}
    raise AccessUnavailable()

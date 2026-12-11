"""Pinecone API error helpers. No client here, so importing this never connects to Pinecone."""


def http_status(error: Exception) -> int | None:
    """The HTTP status of a Pinecone API error, or None. SDK v10 errors carry ``status_code``;
    older SDKs used ``status``, which is all this code used to check, so a 404 or 409 from the
    current SDK was never recognised."""
    for attribute in ("status_code", "status"):
        value = getattr(error, attribute, None)
        if isinstance(value, int):
            return value
    return None

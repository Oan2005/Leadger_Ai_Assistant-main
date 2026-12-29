from app.database.db_connection import connect_to_database

# One round trip per request: is this token's session still valid, and who is the caller?
#
# A token's signature only proves it was issued. Logout deletes the session rows (admin.sign_out
# with scope "global"), deleting a user cascades to their sessions, and a ban sets banned_until;
# all of these must stop the token at once, as Supabase's own /user check did.
#
# Tenant isolation: the row is selected by the token's own session id AND user id, the profile is
# joined on that user id (users.user_id is the primary key) and the company on that profile's
# company_id (companies.company_id is the primary key), so at most one row comes back and every
# column in it belongs to the caller and the caller's own company. Profile columns are NULL for
# an auth user without an app profile, which callers treat exactly as get_user_by_id() -> None.
_REQUEST_CONTEXT_SQL = """
    SELECT u.user_id, u.company_id, u.full_name, u.email, u.role, u.phone, c.namespace, c.plan, c.sso_required
    FROM auth.sessions s
    JOIN auth.users au ON au.id = s.user_id
    LEFT JOIN public.users u ON u.user_id = s.user_id
    LEFT JOIN public.companies c ON c.company_id = u.company_id
    WHERE s.id = %s
      AND s.user_id = %s
      AND (s.not_after IS NULL OR s.not_after > NOW())
      AND au.deleted_at IS NULL
      AND (au.banned_until IS NULL OR au.banned_until <= NOW())
"""
_PROFILE_COLUMNS = ("user_id", "company_id", "full_name", "email", "role", "phone")


def load_request_context(user_id: str, session_id: str) -> dict | None:
    """None when the session is no longer valid. Otherwise ``{"profile": dict | None,
    "namespace", "plan", "sso_required"}``, where ``profile`` has exactly the keys get_user_by_id()
    returns and the rest describe the caller's company (None without a profile)."""
    with connect_to_database(autocommit=True) as conn, conn.cursor() as cur:
        cur.execute(_REQUEST_CONTEXT_SQL, (session_id, user_id))
        row = cur.fetchone()
    if row is None:
        return None
    if row[0] is None:
        return {"profile": None, "namespace": None, "plan": None, "sso_required": False}
    return {"profile": dict(zip(_PROFILE_COLUMNS, row[:6])), "namespace": row[6], "plan": row[7],
            "sso_required": bool(row[8])}

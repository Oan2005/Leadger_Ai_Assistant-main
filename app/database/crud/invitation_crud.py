import logging
from enum import Enum

from fastapi import HTTPException
from psycopg2 import errors
from psycopg2.extras import RealDictCursor

from app.database.db_connection import connect_to_database

logger = logging.getLogger(__name__)


def _status_sql(table: str = "invitations") -> str:
    """The one definition of an invitation's lifecycle, used by the admin list and every token check.
    Accepted wins over everything; a revoked link is dead even if it would also have expired."""
    return f"""
        CASE
            WHEN {table}.accepted_at IS NOT NULL THEN 'accepted'
            WHEN {table}.revoked_at IS NOT NULL THEN 'revoked'
            WHEN {table}.expires_at <= NOW() THEN 'expired'
            ELSE 'pending'
        END
    """


def create_invitation(email, company_id, role, token_hash, admin_id,phone, department_ids=None):
    try:
        with connect_to_database() as conn:
            with conn.cursor() as cur:
                # A fresh invitation replaces any unused one, so only the newest link works.
                # Revoked invitations stay as history; they are already dead and no longer hold the phone number.
                cur.execute("""
                    DELETE FROM invitations
                    WHERE company_id = %s
                      AND LOWER(TRIM(email)) = LOWER(TRIM(%s))
                      AND accepted_at IS NULL
                      AND revoked_at IS NULL;
                """, (company_id, email))
                cur.execute("""
                    INSERT INTO invitations (
                        email,
                        company_id,
                        role,
                        token_hash,
                        created_by,
                        expires_at,
                        phone,
                        department_ids
                    )
                    VALUES (%s, %s, %s, %s, %s, NOW() + INTERVAL '24 hours',%s, %s::uuid[])
                    RETURNING id;
                """, (
                    email,
                    company_id,
                    role,
                    token_hash,
                    admin_id,
                    phone,
                    list(department_ids or []),
                ))

                invitation_id = cur.fetchone()[0]
                if invitation_id is None:
                    return None
            conn.commit()
            return invitation_id
    except errors.UniqueViolation as e:
        if e.diag.constraint_name == "invitations_phone_key":
            raise HTTPException(status_code=409, detail="This phone number is already used in another invitation.")
        raise HTTPException(status_code=409, detail="This invitation already exists.")
    except errors.CheckViolation as e:
        if e.diag.constraint_name == "invitations_role_check":
            raise HTTPException(status_code=400, detail="Role must be one of: admin, hr, employee.")
        raise
    except errors.UndefinedColumn:
        logger.exception("invitations table is missing columns")
        raise HTTPException(
            status_code=500,
            detail="The database schema is out of date. Run the SQL files in app/database/migrations.",
        )


_INVITATION_COLUMNS = ["id","email","company_id","role","token_hash","created_by","phone","created_at","accepted_at","expires_at","revoked_at","status"]


def get_invitation(token_hash):
    """Look an invitation up by the SHA-256 of its link token. `status` is one of
    pending / accepted / revoked / expired, computed by the database clock."""
    try:
        with connect_to_database(autocommit=True) as conn:
            with conn.cursor() as cur:
                cur.execute(f"""
                    SELECT  id,email,company_id,role,token_hash,created_by,phone,created_at,accepted_at,expires_at,revoked_at,
                            {_status_sql()} AS status
                    FROM invitations
                    WHERE token_hash = %s;
                """, (token_hash,))
                record = cur.fetchone()
                if record is None:
                    return None
                return dict(zip(_INVITATION_COLUMNS, record))

    except Exception:
        logger.exception("Failed to look up invitation by token")
        raise
def delete_invitation(invitation_id):
    try:
        with connect_to_database() as conn:
            with conn.cursor() as cur:
                cur.execute("""
                    DELETE FROM invitations
                    WHERE id = %s;
                """, (invitation_id,))

            if cur.rowcount == 0:
                return False
            conn.commit()
            return True
    except Exception as e:
        print(e)
        raise HTTPException(e)
def check_invitation_accepted(email: str, company_id: str | None = None):
    """State of the newest non-revoked invitation for this email, scoped to `company_id` when given
    so one company never learns about another company's invitations.

    Returns None when there is none, True when it was accepted, False when it is still unused."""
    with connect_to_database() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT accepted_at
                FROM invitations
                WHERE LOWER(TRIM(email)) = LOWER(TRIM(%s))
                  AND revoked_at IS NULL
                  AND (%s::uuid IS NULL OR company_id = %s::uuid)
                ORDER BY created_at DESC
                LIMIT 1;
                """,
                (email, company_id, company_id)
            )

            response = cur.fetchone()

            # Email doesn't exist
            if response is None:
                return None

            # Email exists and invitation was accepted
            if response[0] is not None:
                return True

            # Email exists but invitation was NOT accepted
            return False
def mark_as_accepted(token_hash:str):
    """Atomically claim a still-pending invitation. Returns False when it was accepted, revoked or
    expired in the meantime, so a revocation that lands mid-signup still wins."""
    try:
        with connect_to_database() as conn:
            with conn.cursor() as cur:
                cur.execute(
                    """
                    UPDATE invitations
                    SET accepted_at = NOW()
                    WHERE token_hash = %s
                      AND accepted_at IS NULL
                      AND revoked_at IS NULL
                      AND expires_at > NOW()
                    RETURNING id,email,company_id,role,token_hash,created_by,phone,created_at,accepted_at,expires_at;
                    """
                ,(token_hash,))
                response = cur.fetchone()
                columns = ["id","email","company_id","role","token_hash","created_by","phone","created_at","accepted_at","expires_at"]
                if response is None:
                    return False
                return dict(zip(columns, response))
    except Exception as e:
        raise


# ---------------------------------------------------------------------------
# Admin invitation management. Every query here filters on company_id, so an
# admin can only ever see or change their own company's invitations.
# ---------------------------------------------------------------------------

def _select_company_invitations(cur, company_id: str, invitation_id: str | None = None) -> list[dict]:
    cur.execute(
        f"""
        SELECT
            invitations.id,
            invitations.email,
            invitations.phone,
            invitations.role,
            {_status_sql()} AS status,
            invitations.created_at,
            invitations.expires_at,
            invitations.accepted_at,
            invitations.revoked_at,
            inviter.full_name AS invited_by,
            revoker.full_name AS revoked_by,
            COALESCE((SELECT array_agg(d.department_id::text ORDER BY lower(d.name))
                      FROM departments d
                      WHERE d.company_id = invitations.company_id
                        AND d.department_id = ANY(invitations.department_ids)), '{{}}') AS department_ids
        FROM invitations
        LEFT JOIN users AS inviter
               ON inviter.user_id = invitations.created_by AND inviter.company_id = invitations.company_id
        LEFT JOIN users AS revoker
               ON revoker.user_id = invitations.revoked_by AND revoker.company_id = invitations.company_id
        WHERE invitations.company_id = %s
          AND (%s::uuid IS NULL OR invitations.id = %s::uuid)
        ORDER BY invitations.created_at DESC;
        """,
        (company_id, invitation_id, invitation_id),
    )
    return [dict(row) for row in cur.fetchall()]


def list_company_invitations(company_id: str) -> list[dict]:
    """Every invitation the company has sent, newest first, without token hashes."""
    with connect_to_database(autocommit=True) as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            return _select_company_invitations(cur, company_id)


class RevokeOutcome(str, Enum):
    REVOKED = "revoked"
    NOT_FOUND = "not_found"
    ALREADY_ACCEPTED = "already_accepted"
    ALREADY_REVOKED = "already_revoked"
    EXPIRED = "expired"


_OUTCOME_FOR_STATUS = {
    "accepted": RevokeOutcome.ALREADY_ACCEPTED,
    "revoked": RevokeOutcome.ALREADY_REVOKED,
    "expired": RevokeOutcome.EXPIRED,
}


def revoke_invitation(invitation_id: str, company_id: str, revoked_by: str) -> tuple[RevokeOutcome, dict | None]:
    """Revoke a pending invitation that belongs to `company_id`.

    The UPDATE re-checks every condition, so it is safe against a concurrent signup or a second
    revoke: exactly one of them wins. An invitation from another company is reported as NOT_FOUND,
    the same as one that doesn't exist. Returns the outcome and, when revoked, the updated row."""
    with connect_to_database() as conn:
        with conn.cursor(cursor_factory=RealDictCursor) as cur:
            cur.execute(
                """
                UPDATE invitations
                SET revoked_at = NOW(),
                    revoked_by = %s
                WHERE id = %s
                  AND company_id = %s
                  AND accepted_at IS NULL
                  AND revoked_at IS NULL
                  AND expires_at > NOW()
                RETURNING id;
                """,
                (revoked_by, invitation_id, company_id),
            )
            if cur.fetchone() is not None:
                rows = _select_company_invitations(cur, company_id, invitation_id)
                return RevokeOutcome.REVOKED, rows[0]

            cur.execute(
                f"SELECT {_status_sql()} AS status FROM invitations WHERE id = %s AND company_id = %s;",
                (invitation_id, company_id),
            )
            row = cur.fetchone()
            if row is None:
                return RevokeOutcome.NOT_FOUND, None
            return _OUTCOME_FOR_STATUS.get(row["status"], RevokeOutcome.NOT_FOUND), None


if __name__ == '__main__':
    print(get_invitation('e76b069168f4e764b9a23ad82ffd679637695352e8860041c6e1d14dc6c7a45e'))

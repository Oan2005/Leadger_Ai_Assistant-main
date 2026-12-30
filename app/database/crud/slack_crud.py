"""The Slack workspace each company connected (migration 014). ``bot_token`` is always the encrypted
token here; only app/chat_apps/slack.py can read it."""
from psycopg2 import errors
from psycopg2.extras import RealDictCursor

from app.database.db_connection import connect_to_database

_COLUMNS = "company_id::text, team_id, team_name, bot_user_id, bot_token, connected_by::text, connected_at"


class TeamTaken(Exception):
    """Another company already connected this Slack workspace."""


def _one(query: str, params: tuple) -> dict | None:
    with connect_to_database(autocommit=True) as conn, conn.cursor(cursor_factory=RealDictCursor) as cur:
        cur.execute(query, params)
        row = cur.fetchone()
    return dict(row) if row else None


def for_company(company_id: str) -> dict | None:
    return _one(f"SELECT {_COLUMNS} FROM public.slack_connections WHERE company_id = %s", (company_id,))


def for_team(team_id: str) -> dict | None:
    """The connection of a Slack workspace, with its company's plan."""
    return _one(
        f"""SELECT {", ".join("s." + c.strip() for c in _COLUMNS.split(","))}, c.plan
            FROM public.slack_connections s JOIN public.companies c ON c.company_id = s.company_id
            WHERE s.team_id = %s""",
        (team_id,),
    )


def save(company_id: str, team_id: str, team_name: str, bot_user_id: str, bot_token: str, connected_by: str) -> dict:
    """Connects the company, replacing the Slack workspace it had."""
    try:
        return _one(
            f"""INSERT INTO public.slack_connections (company_id, team_id, team_name, bot_user_id, bot_token, connected_by)
                VALUES (%s, %s, %s, %s, %s, %s)
                ON CONFLICT (company_id) DO UPDATE SET team_id = EXCLUDED.team_id, team_name = EXCLUDED.team_name,
                    bot_user_id = EXCLUDED.bot_user_id, bot_token = EXCLUDED.bot_token,
                    connected_by = EXCLUDED.connected_by, connected_at = now()
                RETURNING {_COLUMNS}""",
            (company_id, team_id, team_name, bot_user_id, bot_token, connected_by),
        )
    except errors.UniqueViolation as e:
        if e.diag.constraint_name == "slack_connections_team_key":
            raise TeamTaken() from None
        raise


def remove(company_id: str) -> dict | None:
    """Disconnects the company; returns the connection it had."""
    return _one(f"DELETE FROM public.slack_connections WHERE company_id = %s RETURNING {_COLUMNS}", (company_id,))


def remove_team(team_id: str, removed_at: float) -> dict | None:
    """After Slack says the app was removed at ``removed_at`` (Unix seconds). A connection made since
    then stays: Slack can deliver the message late."""
    return _one(
        f"""DELETE FROM public.slack_connections WHERE team_id = %s AND connected_at <= to_timestamp(%s)
            RETURNING {_COLUMNS}""",
        (team_id, removed_at),
    )

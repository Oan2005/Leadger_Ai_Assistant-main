from app.database.db_connection import connect_to_database


def get_user_role(user_id: str) -> str | None:
    """Return the user's role from PostgreSQL.

    Using the direct Postgres connection is faster than a Supabase REST
    call and avoids a second network round-trip on every authenticated
    request (``get_current_user`` already hits Supabase once).

    Returns the role string, or ``None`` if the user is not found.
    """
    try:
        with connect_to_database(autocommit=True) as con:  # one SELECT: no BEGIN/COMMIT round trips
            with con.cursor() as cur:
                cur.execute(
                    "SELECT role FROM users WHERE user_id = %s;",
                    (user_id,),
                )
                row = cur.fetchone()
                return row[0] if row else None
    except Exception as e:
        return None
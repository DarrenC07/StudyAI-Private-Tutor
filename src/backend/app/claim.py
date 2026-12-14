"""Give courses made before accounts existed (they have no owner, so nobody can see them) to one account.

Run on the computer or server where StudyAI runs, after creating your account:
    python -m app.claim you@example.com

Only someone who can run commands there can do this, so a stranger signing up can never receive them.
"""
import sys

from . import db
from .config import get_settings


def unowned_count(conn: db.Conn) -> int:
    return conn.execute("SELECT count(*) FROM courses WHERE user_id IS NULL").fetchone()[0]


def claim(conn: db.Conn, email: str) -> int:
    user = conn.execute("SELECT id FROM users WHERE email = ? AND is_guest = 0", (email.strip().lower(),)).fetchone()
    if not user:
        raise LookupError(f"No account with the email {email}. Create it in the app first.")
    n = conn.execute("UPDATE courses SET user_id = ? WHERE user_id IS NULL", (user["id"],)).rowcount
    conn.commit()
    return n


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    s = get_settings()
    db.init_db(s.db_target)
    with db.closing(db.connect(s.db_target)) as conn:
        try:
            n = claim(conn, sys.argv[1])
        except LookupError as e:
            sys.exit(str(e))
    print(f"{n} course(s) now belong to {sys.argv[1]}.")

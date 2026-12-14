"""Account chores for the server's owner, run on the computer or server where StudyAI runs:

    python -m app.users list                       # every account (not guests)
    python -m app.users verify you@example.com     # mark an email as confirmed (e.g. your own, on a server
                                                   #   limited to ALLOWED_EMAILS that can't send email)
    python -m app.users password you@example.com   # set a new password (asks for it); signs out every device
    python -m app.users delete someone@example.com # delete the account, its courses and its uploaded files

Only someone who can run commands there can do these, so they are safe to offer.
"""
import getpass
import sys

from . import account, auth, db
from .config import get_settings


def _user(conn: db.Conn, email: str):
    u = conn.execute("SELECT * FROM users WHERE email = ? AND is_guest = 0", (email.strip().lower(),)).fetchone()
    if not u:
        raise LookupError(f"No account with the email {email}.")
    return u


def main(argv: list[str]) -> str:
    if not argv or argv[0] not in ("list", "verify", "password", "delete") or (argv[0] != "list" and len(argv) != 2):
        raise SystemExit(__doc__)
    s = get_settings()
    db.init_db(s.db_target)
    with db.closing(db.connect(s.db_target)) as conn:
        if argv[0] == "list":
            rows = conn.execute("""SELECT u.email, u.email_verified, u.created_at,
                                          (SELECT count(*) FROM courses c WHERE c.user_id = u.id) AS courses
                                   FROM users u WHERE is_guest = 0 ORDER BY u.id""").fetchall()
            return "\n".join(f"{r['email']}  {'confirmed' if r['email_verified'] else 'NOT confirmed'}  "
                             f"{r['courses']} course(s)  since {r['created_at']}" for r in rows) or "No accounts yet."
        u = _user(conn, argv[1])
        if argv[0] == "verify":
            conn.execute("UPDATE users SET email_verified = 1 WHERE id = ?", (u["id"],))
            conn.commit()
            return f"{u['email']} is confirmed."
        if argv[0] == "password":
            pw = getpass.getpass("New password (at least 8 characters): ")
            if len(pw) < 8:
                raise SystemExit("Too short.")
            conn.execute("UPDATE users SET password_hash = ? WHERE id = ?", (auth.hash_password(pw), u["id"]))
            conn.execute("DELETE FROM sessions WHERE user_id = ?", (u["id"],))
            conn.commit()
            return f"Password set for {u['email']}; every device was signed out."
        if input(f"Delete {u['email']} and all their courses and files? Type the email to confirm: ").strip().lower() \
                != u["email"]:
            raise SystemExit("Not deleted.")
        account.delete_user_data(conn, s.uploads_dir, u["id"])
        return f"Deleted {u['email']}."


if __name__ == "__main__":
    try:
        print(main(sys.argv[1:]))
    except LookupError as e:
        sys.exit(str(e))

"""Stop anyone from trying thousands of passwords or making thousands of accounts."""

from __future__ import annotations

from accounts.database import Connection, moment


def count_try(db: Connection, key: str, minutes: float) -> int:
    """Note one more try and return how many there were in the last ``minutes``.

    The count starts again once that time has passed since the first try. It is
    one statement, so two tries at the same moment are both counted.
    """
    start = moment(minutes=-minutes)
    row = db.one(
        """INSERT INTO attempts (key, tries, since) VALUES (?, 1, ?)
           ON CONFLICT (key) DO UPDATE SET
             tries = CASE WHEN attempts.since < ? THEN 1 ELSE attempts.tries + 1 END,
             since = CASE WHEN attempts.since < ? THEN excluded.since ELSE attempts.since END
           RETURNING tries""", key, moment(), start, start)
    return row["tries"] if row else 1


def forget_tries(db: Connection, key: str) -> None:
    db.run("DELETE FROM attempts WHERE key = ?", key)


def forget_old_tries(db: Connection) -> None:
    db.run("DELETE FROM attempts WHERE since < ?", moment(days=-1))

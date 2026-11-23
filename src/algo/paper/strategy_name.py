# ruff: noqa: E501
"""What the person calls the strategy behind a paper or live account, for order tables and messages (one place, so the portal and Telegram say the same thing)."""

from __future__ import annotations

from uuid import UUID

import psycopg

MAX = 40  # a table cell and a chat message


def display(config_name: str | None, definition_name: str | None, strategy_id: str) -> str:
    """The saved strategy's name, else its definition's own name, else the id as words; cut to MAX characters."""
    name = config_name or definition_name or strategy_id.replace("_", " ").capitalize()
    return name if len(name) <= MAX else name[: MAX - 1] + "…"


def of_account(conn: psycopg.Connection, key: UUID) -> str | None:
    """The display name of the strategy an account (its key) runs, None when there is no such account."""
    row = conn.execute(
        "SELECT c.name, a.definition->>'name', a.strategy_id FROM paper_account a LEFT JOIN strategy_config c ON c.config_id = a.config_id WHERE a.user_id=%s",
        (key,),
    ).fetchone()
    return None if row is None else display(row[0], row[1], row[2])

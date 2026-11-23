# ruff: noqa: E501
"""Saved, named strategy settings per user (strategy_config, migration 040).

A paper account runs the settings copied onto it (paper_account.universe / max_instruments / timeframe / params), so the
runner is untouched. `use` copies a config onto the caller's account and remembers which; `update` rewrites the config and
every account using it, so editing a config is how its settings change everywhere. A config belongs to one user: another
person's id looks like it does not exist."""

from __future__ import annotations

from datetime import datetime
from typing import Any
from uuid import UUID

import psycopg
from psycopg.types.json import Jsonb

from algo.factory import registry
from algo.paper import book
from algo.paper.book import PaperError, _check_settings
from algo.strategy import stage

COLUMNS = "config_id, name, strategy_id, universe, max_instruments, timeframe, params, screen, created_at, hidden, definition, (EXISTS (SELECT 1 FROM paper_account a WHERE a.config_id = c.config_id) OR EXISTS (SELECT 1 FROM paper_account_strategy s WHERE s.config_id = c.config_id)) AS in_use"
KEYS = [
    "config_id", "name", "strategy_id", "universe", "max_instruments", "timeframe", "params", "screen", "created_at", "hidden", "definition", "in_use",
]  # fmt: skip


SEGMENTS = (
    "segments"  # the universe of a screener strategy: its market-cap classes live in `screen`
)


class ConfigError(ValueError):
    pass


def _check(name: str, universe: str, max_instruments: int | None, timeframe: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= 60:
        raise ConfigError("the name must be 1 to 60 characters")
    try:
        _check_settings("nifty50" if universe == SEGMENTS else universe, max_instruments, timeframe)
    except PaperError as e:
        raise ConfigError(str(e)) from e
    return name


def _taken() -> ConfigError:
    return ConfigError("you already have a strategy with that name")


# Saved strategies are shared by every login (a personal platform): `owner` is who saved one, not who may see or use it.
def get(conn: psycopg.Connection, owner: UUID, config_id: UUID) -> dict[str, Any] | None:
    row = conn.execute(
        f"SELECT {COLUMNS} FROM strategy_config c WHERE config_id=%s",
        (config_id,),
    ).fetchone()
    return None if row is None else dict(zip(KEYS, row, strict=True))


def _need(conn: psycopg.Connection, owner: UUID, config_id: UUID) -> dict[str, Any]:
    found = get(conn, owner, config_id)
    if found is None:
        raise ConfigError("no such strategy")
    return found


def list_for(conn: psycopg.Connection, owner: UUID) -> list[dict[str, Any]]:
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM strategy_config c ORDER BY created_at, name",
    ).fetchall()
    mine = {  # what THIS person's accounts run: a strategy another login runs is not ticked for them (deleting or hiding it stays refused for everyone)
        r[0]
        for r in conn.execute(
            "SELECT config_id FROM paper_account WHERE owner_user_id=%s AND config_id IS NOT NULL"
            " UNION SELECT s.config_id FROM paper_account_strategy s JOIN paper_account a ON a.user_id=s.user_id WHERE a.owner_user_id=%s",
            (owner, owner),
        ).fetchall()
    }
    out = [dict(zip(KEYS, r, strict=True)) for r in rows]
    return [{**c, "in_use": c["config_id"] in mine} for c in out]


def create(
    conn: psycopg.Connection,
    owner: UUID,
    *,
    name: str,
    universe: str,
    max_instruments: int | None,
    timeframe: str,
    params: dict[str, Any],
    now: datetime,
    strategy_id: str = "trend_pullback",
    screen: dict[str, Any] | None = None,
    definition: dict[str, Any] | None = None,
) -> UUID:
    name = _check(name, universe, max_instruments, timeframe)
    try:
        with conn.transaction():
            row = conn.execute(
                "INSERT INTO strategy_config (owner_user_id, name, strategy_id, universe, max_instruments, timeframe, params, screen, created_at, definition) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) RETURNING config_id",
                (
                    owner,
                    name,
                    strategy_id,
                    universe,
                    max_instruments,
                    timeframe,
                    Jsonb(params),
                    None if screen is None else Jsonb(screen),
                    now,
                    None if definition is None else Jsonb(definition),
                ),
            ).fetchone()
    except psycopg.errors.UniqueViolation as e:
        raise _taken() from e
    assert row is not None
    config_id: UUID = row[0]
    return config_id


def update(
    conn: psycopg.Connection,
    owner: UUID,
    config_id: UUID,
    *,
    name: str,
    universe: str,
    max_instruments: int | None,
    timeframe: str,
    params: dict[str, Any],
    screen: dict[str, Any] | None = None,
) -> None:
    if (_need(conn, owner, config_id)["screen"] is None) != (screen is None):
        raise ConfigError("a screener strategy stays a screener, and any other stays what it is")
    name = _check(name, universe, max_instruments, timeframe)
    try:
        with conn.transaction():
            conn.execute(
                "UPDATE strategy_config SET name=%s, universe=%s, max_instruments=%s, timeframe=%s, params=%s, screen=%s WHERE config_id=%s",
                (
                    name,
                    universe,
                    max_instruments,
                    timeframe,
                    Jsonb(params),
                    None if screen is None else Jsonb(screen),
                    config_id,
                ),
            )
            conn.execute(
                "UPDATE paper_account SET universe=%s, max_instruments=%s, timeframe=%s, params=%s, screen=%s WHERE config_id=%s",
                (
                    universe,
                    max_instruments,
                    timeframe,
                    Jsonb(params),
                    None if screen is None else Jsonb(screen),
                    config_id,
                ),
            )
    except psycopg.errors.UniqueViolation as e:
        raise _taken() from e


def view(conn: psycopg.Connection, c: dict[str, Any]) -> dict[str, Any]:
    """What a paper account stores for this saved strategy (a registered JSON strategy runs its definition itself, on the index it names, with no study behind it)."""
    if c["definition"] is None:
        definition, params, screen, kind = None, c["params"], c["screen"], c["strategy_id"]
    else:
        definition = {
            "definition": registry.get(
                conn, c["definition"]["strategy_id"], c["definition"]["version"]
            ).canonical(),
            "universe": None,
            "experiment_id": None,
            "name": c["name"],
        }
        params, screen, kind = {}, None, "dsl"
    return {
        "strategy_id": kind, "universe": c["universe"], "max_instruments": c["max_instruments"], "timeframe": c["timeframe"],
        "params": params, "screen": screen, "definition": definition, "name": c["name"],
    }  # fmt: skip


def use(conn: psycopg.Connection, owner: UUID, config_id: UUID, mode: str = "PAPER") -> None:
    """Give this person's paper (or live) account the strategy. A LIVE account runs only a strategy in the LIVE stage."""
    c = _need(conn, owner, config_id)
    if c["hidden"]:
        raise ConfigError("this strategy is hidden: show it again on the Strategies page first")
    if mode == "LIVE" and stage.current(conn, config_id) != "LIVE":
        raise ConfigError("a live account runs only a strategy promoted to the LIVE stage")
    v, key = view(conn, c), book.account_key(owner, mode)
    done = conn.execute(
        "UPDATE paper_account SET strategy_id=%s, universe=%s, max_instruments=%s, timeframe=%s, params=%s, screen=%s, definition=%s, config_id=%s WHERE user_id=%s",
        (
            v["strategy_id"],
            v["universe"],
            v["max_instruments"],
            v["timeframe"],
            Jsonb(v["params"]),
            None if v["screen"] is None else Jsonb(v["screen"]),
            None if v["definition"] is None else Jsonb(v["definition"]),
            config_id,
            key,
        ),
    )
    if done.rowcount == 0:
        raise ConfigError(f"no {mode.lower()} account yet")
    conn.execute("DELETE FROM paper_account_strategy WHERE user_id=%s", (key,))


def use_many(
    conn: psycopg.Connection, owner: UUID, config_ids: list[UUID], mode: str = "PAPER"
) -> None:
    """Run all of these strategies on the account: the first is its primary one, and with two or more the daily run counts the buy and sell votes of every one. A live account runs exactly one."""
    ids = list(dict.fromkeys(config_ids))
    if not ids:
        raise ConfigError("pick at least one strategy")
    if mode == "LIVE" and len(ids) > 1:
        raise ConfigError("a live account runs one strategy")
    if any(_need(conn, owner, i)["hidden"] for i in ids):
        raise ConfigError("this strategy is hidden: show it again on the Strategies page first")
    use(conn, owner, ids[0], mode)  # checks the account, and clears any earlier selection
    if len(ids) > 1:
        key = book.account_key(owner, mode)
        for i in ids:
            conn.execute(
                "INSERT INTO paper_account_strategy (user_id, config_id) VALUES (%s,%s)", (key, i)
            )


def selected(conn: psycopg.Connection, user_id: UUID) -> list[dict[str, Any]]:
    """The account-shaped settings of every strategy this account runs together (empty unless it runs two or more)."""
    rows = conn.execute(
        f"SELECT {COLUMNS} FROM strategy_config c JOIN paper_account_strategy s USING (config_id) WHERE s.user_id=%s ORDER BY c.created_at, c.name",
        (user_id,),
    ).fetchall()
    return [view(conn, dict(zip(KEYS, r, strict=True))) for r in rows]


def delete(conn: psycopg.Connection, owner: UUID, config_id: UUID) -> None:
    if _need(conn, owner, config_id)["in_use"]:
        raise ConfigError("this strategy is in use by your paper account; pick another first")
    conn.execute("DELETE FROM strategy_config WHERE config_id=%s", (config_id,))


def set_hidden(conn: psycopg.Connection, owner: UUID, config_id: UUID, hidden: bool) -> None:
    """Hide a strategy from the chart dropdown and the paper-trading picker (or show it again). Nothing is deleted; the strategy a paper or live account is running cannot be hidden."""
    c = _need(conn, owner, config_id)
    if hidden and c["in_use"]:
        raise ConfigError(
            "an account is running this strategy: switch it to another first, then hide this one"
        )
    conn.execute("UPDATE strategy_config SET hidden=%s WHERE config_id=%s", (hidden, config_id))

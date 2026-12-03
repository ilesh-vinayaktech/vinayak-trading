"""Fetching the official fee documents: one source that fails never stops the others."""

from collections.abc import Callable, Mapping, Set
from urllib.error import HTTPError


def capture(
    sources: Mapping[str, str],
    fetch: Callable[[str], bytes],
    store: Callable[[str, str, bytes], None],
    say: Callable[[str], None],
    *,
    by_hand: Set[str],
) -> bool:
    """False when a source failed. `by_hand` names the sources known to refuse servers: their 403 is
    reported and passes, because a rerun cannot change it."""
    ok = True
    for name, url in sources.items():
        try:
            data = fetch(url)
        except OSError as e:  # URLError, HTTPError and timeouts
            refused = name in by_hand and isinstance(e, HTTPError) and e.code == 403
            note = "refused as expected: check it by hand" if refused else "FAILED"
            say(f"{name:22} {note}: {e} {url}")
            ok = ok and refused
            continue
        store(name, url, data)
    return ok

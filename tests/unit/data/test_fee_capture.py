from email.message import Message
from urllib.error import HTTPError, URLError

from algo.data.fee_capture import capture

SOURCES = {"a": "https://a", "cdsl": "https://cdsl", "b": "https://b"}


def run(errors, by_hand=frozenset({"cdsl"})):
    kept, said = [], []

    def fetch(url):
        if url in errors:
            raise errors[url]
        return url.encode()

    ok = capture(SOURCES, fetch, lambda n, u, d: kept.append(n), said.append, by_hand=by_hand)
    return ok, kept, said


def forbidden(url):
    return HTTPError(url, 403, "Forbidden", Message(), None)


def test_every_source_is_stored():
    assert run({}) == (True, ["a", "cdsl", "b"], [])


def test_a_failed_source_is_reported_does_not_stop_the_others_and_fails_the_run():
    ok, kept, said = run({"https://a": URLError("timed out")})
    assert not ok and kept == ["cdsl", "b"]
    assert "a" in said[0] and "timed out" in said[0]


def test_a_refusal_by_a_source_known_to_refuse_servers_is_reported_but_passes():
    ok, kept, said = run({"https://cdsl": forbidden("https://cdsl")})
    assert ok and kept == ["a", "b"]
    assert "by hand" in said[0]


def test_any_other_error_from_that_source_or_a_refusal_elsewhere_still_fails():
    assert not run({"https://cdsl": URLError("timed out")})[0]
    assert not run({"https://b": forbidden("https://b")})[0]

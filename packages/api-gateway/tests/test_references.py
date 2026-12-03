"""suveryn-tracker#294: every reference handed out on the appliance, for an administrator, for 30 days.

A failure nobody planned for hands its reference over as a file (``messages.hand_over``), by this server or by the
appliance's own tools; the gateway takes the files into its database, keeps them 30 days and lists them. An entry is
the reference, when, the part and the code, and its log line for Copy on Status (#300: the version, the request as
its route template, the exception's type and where it was raised): never what the exception said, nor a value sent
in the request. Fictional values only.
"""

import json
import os
from datetime import UTC, datetime, timedelta

import httpx
import pytest
from fastapi.testclient import TestClient
from suveryn_api_gateway.app import create_app
from suveryn_api_gateway.auth import Authenticator, OIDCProvider
from suveryn_api_gateway.problems import part_of
from suveryn_api_gateway.references import FailureReference, ReferenceStore, normalised, take_in
from suveryn_harness import LlamaServerClient, LLMSettings
from suveryn_harness.messages import hand_over
from test_auth import SETTINGS, FakeKeycloak
from test_usage import as_user

URL = os.environ.get("SUVERYN_TEST_DATABASE_URL")
needs_db = pytest.mark.skipif(not URL, reason="SUVERYN_TEST_DATABASE_URL not set")
NOW = datetime.now(UTC)


class FakeReferences:
    """The store as the routes use it, in memory."""

    def __init__(self):
        self.kept: dict[str, FailureReference] = {}
        self.purged = 0

    def keep(self, entries):
        for e in entries:
            self.kept.setdefault(e.ref, e)

    def recent(self, find=None, days=30):
        since = datetime.now(UTC) - timedelta(days=days)
        found = [e for e in self.kept.values() if e.at >= since and (find is None or e.ref.replace("-", "") == find)]
        return sorted(found, key=lambda e: e.at, reverse=True)

    def purge(self, days=30):
        self.purged += 1


def folder():
    from suveryn_harness.messages import handover_folder
    return handover_folder()


def test_what_is_handed_over_is_taken_in_once_and_a_file_that_isnt_one_is_set_aside(caplog):
    store = FakeReferences()
    hand_over("7F3K-92QD", "backup", at=NOW - timedelta(hours=1))
    hand_over("AB2C-3DEF", "answer", at=NOW)
    hand_over("GH4J-5KLM", "clock", at=NOW - timedelta(days=31))  # older than 30 days: dropped
    (folder() / "nonsense.json").write_text(json.dumps({"ref": "Peeters", "at": NOW.isoformat(), "part": "backup",
                                                        "code": "system.internal"}))
    (folder() / "refused.json").write_text(json.dumps({"ref": "NP2Q-RS3T", "at": NOW.isoformat(), "part": "backup",
                                                       "code": "upload.too_large"}))  # not an unplanned failure's code
    (folder() / "naive.json").write_text(json.dumps({"ref": "UV4W-XY5Z", "at": "2026-12-01T10:00:00", "part": "backup",
                                                     "code": "system.internal"}))  # a time without its zone
    assert take_in(store, folder()) == 2
    assert sorted(store.kept) == ["7F3K-92QD", "AB2C-3DEF"] and store.kept["7F3K-92QD"].part == "backup"
    assert sorted(p.name for p in folder().iterdir()) == ["naive.unreadable", "nonsense.unreadable", "refused.unreadable"]
    assert "Peeters" not in caplog.text  # logged by its file's name only
    assert take_in(store, folder()) == 0 and len(store.kept) == 2  # set aside: never read again

    # a file handed over before #300 has no log line: still taken in, without one. A part of one without its shape
    # (a message where a type should be, a value in the request) is left out: whoever wrote the file
    (folder() / "BC2D-3EFG.json").write_text(json.dumps({"ref": "BC2D-3EFG", "at": NOW.isoformat(), "part": "setup",
                                                         "code": "system.internal"}))
    (folder() / "HJ4K-5LMN.json").write_text(json.dumps({
        "ref": "HJ4K-5LMN", "at": NOW.isoformat(), "part": "clock", "code": "system.internal", "version": "1.2.0\nPeeters",
        "request": "GET /v1/cases?name=Peeters", "error": "FileNotFoundError: /srv/Peeters.pdf", "where": "x" * 900}))
    (folder() / "JK5L-6MNP.json").write_text(json.dumps({
        "ref": "JK5L-6MNP", "at": NOW.isoformat(), "part": "backup", "code": "system.internal", "version": "1.2.0 · core a34d3fb",
        "request": None, "error": "OSError", "where": "suveryn-backup:1012 copy_set < suveryn-backup:1288 nightly"}))
    assert take_in(store, folder()) == 3
    old, odd, good = store.kept["BC2D-3EFG"], store.kept["HJ4K-5LMN"], store.kept["JK5L-6MNP"]
    assert (old.version, old.request, old.error, old.where) == (None, None, None, None)
    assert (odd.version, odd.request, odd.error, odd.where) == (None, None, None, None)
    assert (good.version, good.error, good.where) == ("1.2.0 · core a34d3fb", "OSError", "suveryn-backup:1012 copy_set < suveryn-backup:1288 nightly")


def test_a_reference_as_typed_is_compared_without_case_spaces_or_dash():
    """The cases the chat UI's search passes too (reference_cases.json, #296): one way to compare, tested on both."""
    from pathlib import Path
    cases = json.loads((Path(__file__).parent / "reference_cases.json").read_text(encoding="utf-8"))["cases"]
    assert [normalised(c["typed"]) for c in cases] == [c["normalised"] for c in cases]


def test_a_request_is_its_method_and_route_template_and_before_routing_its_method_alone():
    """#300, as OpenTelemetry's http.route: never a value sent in it."""
    from types import SimpleNamespace

    from suveryn_api_gateway.problems import route_of
    from suveryn_harness.messages import ROUTE
    routed = SimpleNamespace(method="PUT", scope={"route": SimpleNamespace(path="/v1/cases/{case_id}/members/{user}")})
    assert route_of(routed) == "PUT /v1/cases/{case_id}/members/{user}" and ROUTE.fullmatch(route_of(routed))
    assert route_of(SimpleNamespace(method="POST", scope={})) == "POST"  # signing in, before any route matched


@pytest.mark.parametrize("path, part", [
    ("/v1/chat", "answer"), ("/v1/conversations/x/questions", "answer"), ("/v1/documents/jobs/x", "document"),
    ("/v1/cases/x/playbooks/deed-intake/runs", "playbook"), ("/v1/admin/status", "administration"),
    ("/v1/users/me/avatar", "request"), ("/v1/cases", "request")])
def test_a_request_says_what_it_was_doing(path, part):
    assert part_of(path) == part


def test_a_failure_nobody_planned_for_is_listed_for_an_administrator_and_nobody_else():
    kc, store = FakeKeycloak(), FakeReferences()
    auth = Authenticator(SETTINGS, OIDCProvider(SETTINGS, transport=httpx.MockTransport(kc.handler)))
    app = create_app(LlamaServerClient(LLMSettings(base_url="http://llm"), transport=httpx.MockTransport(lambda r: httpx.Response(404))),
                     load_documents=False, auth=auth, references=store)

    @app.get("/v1/documents/test/{name}/unplanned")
    async def unplanned(name: str):
        raise FileNotFoundError("/srv/suveryn/originals/Echtscheiding Peeters.pdf")

    hand_over("7F3K-92QD", "backup", at=NOW - timedelta(minutes=5))  # one of the appliance's tools
    with TestClient(app) as c:
        user, admin = as_user(kc, "u-bob"), as_user(kc, "u-alice", admin=True)
        ref = c.get("/v1/documents/test/Peeters/unplanned", headers=user).json()["params"]["ref"]
        assert c.get("/v1/admin/references", headers=user).status_code == 403
        r = c.get("/v1/admin/references", headers=admin)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["days"] == 30
        assert [(e["ref"], e["part"], e["code"]) for e in body["references"]] == [
            (ref, "document", "system.internal"), ("7F3K-92QD", "backup", "system.internal")]  # newest first
        mine = body["references"][0]
        assert (mine["request"], mine["error"]) == ("GET /v1/documents/test/{name}/unplanned", "FileNotFoundError")
        assert "test_references.py" in mine["where"] and body["references"][1]["request"] is None
        assert "Peeters" not in r.text and "originals" not in r.text  # never the message, nor a value sent
        found = c.get("/v1/admin/references", params={"find": ref.lower().replace("-", " ")}, headers=admin).json()
        assert [e["ref"] for e in found["references"]] == [ref]
        assert c.get("/v1/admin/references", params={"find": "ZZZZ-ZZZZ"}, headers=admin).json()["references"] == []
    assert list(folder().glob("*.json")) == []  # taken in


def test_without_a_database_the_files_wait_and_the_list_says_it_is_unavailable():
    app = create_app(LlamaServerClient(LLMSettings(base_url="http://llm")), load_documents=False, auth=Authenticator.disabled())
    hand_over("7F3K-92QD", "setup")
    with TestClient(app) as c:
        r = c.get("/v1/admin/references")
    assert (r.status_code, r.json()["code"]) == (503, "system.unavailable")
    assert [p.name for p in folder().glob("*.json")] == ["7F3K-92QD.json"]  # still there for when it is back


@needs_db
def test_a_table_made_before_the_log_line_gains_it_and_keeps_its_references():
    """#300: the table #294 made has no log line; a gateway starting on it adds the columns, safe to repeat."""
    import psycopg
    with psycopg.connect(URL, autocommit=True) as conn:
        conn.execute("DROP TABLE IF EXISTS failure_references")
        conn.execute("CREATE TABLE failure_references (ref text PRIMARY KEY, at timestamptz NOT NULL, part text NOT NULL,"
                     " code text NOT NULL)")
        conn.execute("INSERT INTO failure_references VALUES ('6666-7777', now(), 'backup', 'system.internal')")
    ReferenceStore(URL)
    store = ReferenceStore(URL)  # twice: changes nothing
    [old] = [e for e in store.recent() if e.ref == "6666-7777"]
    assert (old.part, old.version, old.error) == ("backup", None, None)


@needs_db
def test_the_database_keeps_a_reference_30_days_finds_it_and_forgets_it_after():
    store = ReferenceStore(URL)
    mine = [f"{c}{c}{c}{c}-{d}{d}{d}{d}" for c, d in zip("23", "45")]
    store._execute("DELETE FROM failure_references WHERE ref = ANY(%s)", (mine,))
    store.keep([FailureReference(ref=mine[0], at=NOW - timedelta(days=2), part="restore", code="system.internal",
                                 version="1.2.0 · core a34d3fb", error="OSError", where="restore:88 run"),
                FailureReference(ref=mine[1], at=NOW - timedelta(days=40), part="clock", code="system.internal")])
    store.keep([FailureReference(ref=mine[0], at=NOW, part="answer", code="system.internal")])  # again: changes nothing
    listed = [e for e in store.recent() if e.ref in mine]
    assert [(e.ref, e.part) for e in listed] == [(mine[0], "restore")]  # the 40-day-old one isn't listed
    assert (listed[0].version, listed[0].request, listed[0].error, listed[0].where) == \
        ("1.2.0 · core a34d3fb", None, "OSError", "restore:88 run")  # its log line (#300)
    assert [e.ref for e in store.recent(normalised(mine[0].lower()))] == [mine[0]]
    store.purge()
    assert store._execute("SELECT ref FROM failure_references WHERE ref = ANY(%s)", (mine,)).fetchall() == [(mine[0],)]


def test_a_database_that_is_down_makes_no_reference_and_the_files_wait(caplog, handed_over):
    """The review of #294: a database that is down is known (Status says so on its own); taking the references in
    then must not make an unplanned failure of it every minute, which would fill the list once it is back."""
    import psycopg
    from suveryn_api_gateway.routes.common import Database
    from suveryn_api_gateway.routes.status import references_taken_in

    class Down(FakeReferences):
        def keep(self, entries):
            raise psycopg.OperationalError("the connection is lost")

    hand_over("7F3K-92QD", "clock")
    assert references_taken_in(Database("reference", Down()), purge=True) is None
    assert handed_over() == {"7F3K-92QD": "clock"}  # still there, and nothing new
    assert "OperationalError" in caplog.text and "internal" not in caplog.text


def test_background_work_that_fails_is_listed_as_background(monkeypatch, handed_over):
    """Status's own minute, the gateway's background work: its reference is handed over too (criterion 1)."""
    import asyncio

    from suveryn_api_gateway.routes import status

    async def check(self, state):
        raise RuntimeError("nobody planned for this")

    async def one_minute():
        monkeypatch.setattr(status.StatusMonitor, "check", check)
        task = asyncio.create_task(status.StatusMonitor().run(object()))
        await asyncio.sleep(0.2)
        task.cancel()
    asyncio.run(one_minute())
    assert list(handed_over().values()) == ["background"]
    [entry] = handed_over(whole=True).values()  # its log line (#300): no request was being answered
    assert (entry["request"], entry["error"]) == (None, "RuntimeError") and "status.py" in entry["where"]


def test_handing_over_never_fails_the_failure_and_says_once_that_it_cant(tmp_path, monkeypatch, caplog):
    """The review of #294: a home that isn't there (a service's user has none) or a folder that can't be written to
    loses the file, says so once in the log, and never the failure's own answer."""
    from pathlib import Path

    import suveryn_harness.messages as messages

    def no_home():
        raise RuntimeError("Could not determine home directory.")
    monkeypatch.setattr(Path, "home", no_home)
    monkeypatch.setattr(messages, "_handover_failed", False)
    assert hand_over("7F3K-92QD", "backup") is True  # the folder is given: the home is never asked for
    monkeypatch.delenv("SUVERYN_REFERENCES_DIR")
    assert hand_over("AB2C-3DEF", "backup") is False and hand_over("GH4J-5KLM", "backup") is False
    assert caplog.text.count("can't be handed over") == 1  # said once


def test_what_the_folder_set_aside_goes_after_30_days_and_a_half_written_file_after_an_hour():
    import os as _os

    from suveryn_api_gateway.references import tidy

    old = datetime.now(UTC).timestamp() - 31 * 86400
    f = folder()
    f.mkdir(parents=True, exist_ok=True)
    for name, mtime in (("a.unreadable", old), ("b.unreadable", None), (".7F3K-92QD.json.part", old), (".AB2C-3DEF.json.part", None)):
        (f / name).write_text("x")
        if mtime:
            _os.utime(f / name, (mtime, mtime))
    tidy(f)
    assert sorted(p.name for p in f.iterdir()) == [".AB2C-3DEF.json.part", "b.unreadable"]


def test_the_list_says_the_appliances_time_zone_a_reference_is_copied_in(monkeypatch):
    """#296: Copy writes a reference's time in the appliance's zone, named; the list says which."""
    from suveryn_api_gateway.routes import backups
    monkeypatch.setenv("TZ", "Europe/Brussels")
    assert backups.appliance_zone_name() == "Europe/Brussels"
    monkeypatch.setenv("TZ", "Not/AZone")  # set wrong: where /etc/localtime leads
    monkeypatch.setattr(backups.os.path, "realpath",  # as the appliance's links lead (the data partition's, then zoneinfo)
                        lambda p, **_: "/usr/share/zoneinfo/Europe/Paris" if p == "/etc/localtime" else p)
    assert backups.appliance_zone_name() == "Europe/Paris"
    monkeypatch.setattr(backups.os.path, "realpath", lambda p, **_: "/etc/localtime")
    assert backups.appliance_zone_name() is None  # a copied file: no name; the list then says UTC

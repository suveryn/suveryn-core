"""suveryn-tracker#294: every reference handed out on the appliance, for an administrator, for 30 days.

A failure nobody planned for hands its reference over as a file (``messages.hand_over``), by this server or by the
appliance's own tools; the gateway takes the files into its database, keeps them 30 days and lists them. An entry is
the reference, when, the part and the code: never what the exception said. Fictional values only.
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


def test_a_reference_as_typed_is_compared_without_case_spaces_or_dash():
    assert normalised("7f3k 92qd") == normalised("7F3K-92QD") == "7F3K92QD"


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

    @app.get("/v1/documents/test/unplanned")
    async def unplanned():
        raise FileNotFoundError("/srv/suveryn/originals/Echtscheiding Peeters.pdf")

    hand_over("7F3K-92QD", "backup", at=NOW - timedelta(minutes=5))  # one of the appliance's tools
    with TestClient(app) as c:
        user, admin = as_user(kc, "u-bob"), as_user(kc, "u-alice", admin=True)
        ref = c.get("/v1/documents/test/unplanned", headers=user).json()["params"]["ref"]
        assert c.get("/v1/admin/references", headers=user).status_code == 403
        r = c.get("/v1/admin/references", headers=admin)
        assert r.status_code == 200, r.text
        body = r.json()
        assert body["days"] == 30
        assert [(e["ref"], e["part"], e["code"]) for e in body["references"]] == [
            (ref, "document", "system.internal"), ("7F3K-92QD", "backup", "system.internal")]  # newest first
        assert "Peeters" not in r.text and "FileNotFound" not in r.text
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
def test_the_database_keeps_a_reference_30_days_finds_it_and_forgets_it_after():
    store = ReferenceStore(URL)
    mine = [f"{c}{c}{c}{c}-{d}{d}{d}{d}" for c, d in zip("23", "45")]
    store._execute("DELETE FROM failure_references WHERE ref = ANY(%s)", (mine,))
    store.keep([FailureReference(ref=mine[0], at=NOW - timedelta(days=2), part="restore", code="system.internal"),
                FailureReference(ref=mine[1], at=NOW - timedelta(days=40), part="clock", code="system.internal")])
    store.keep([FailureReference(ref=mine[0], at=NOW, part="answer", code="system.internal")])  # again: changes nothing
    listed = [e for e in store.recent() if e.ref in mine]
    assert [(e.ref, e.part) for e in listed] == [(mine[0], "restore")]  # the 40-day-old one isn't listed
    assert [e.ref for e in store.recent(normalised(mine[0].lower()))] == [mine[0]]
    store.purge()
    assert store._execute("SELECT ref FROM failure_references WHERE ref = ANY(%s)", (mine,)).fetchall() == [(mine[0],)]

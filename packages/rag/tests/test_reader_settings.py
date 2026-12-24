"""What the reader's variables mean, where a wrong reading would matter most (suveryn-tracker#187): the one word that
lets the reader run without its sandbox, and the words that turn its isolation off."""

import pytest
from suveryn_limits import limits
from suveryn_rag.config import RagSettings
from suveryn_rag.isolation import reader_settings


@pytest.mark.parametrize("value", ["true", "yes", "on", "TRUE", "2", " 1", "y"])
def test_the_reader_runs_unsandboxed_for_1_alone(monkeypatch, value):
    monkeypatch.setenv("SUVERYN_EXTRACT_UNSANDBOXED", value)
    assert RagSettings.from_env().extract_unsandboxed is False
    monkeypatch.setenv("SUVERYN_EXTRACT_UNSANDBOXED", "1")
    assert RagSettings.from_env().extract_unsandboxed is True


@pytest.mark.parametrize("value", ["false", "no", "0", " off", "disabled"])
def test_the_readers_isolation_and_spare_go_off_for_off_alone(monkeypatch, value):
    monkeypatch.setenv("SUVERYN_EXTRACT_ISOLATION", value)
    monkeypatch.setenv("SUVERYN_EXTRACT_SPARE", value)
    made = RagSettings.from_env()
    assert made.isolate_extraction is True and made.extract_spare is True
    monkeypatch.setenv("SUVERYN_EXTRACT_ISOLATION", "OFF")
    monkeypatch.setenv("SUVERYN_EXTRACT_SPARE", "Off")
    made = RagSettings.from_env()
    assert made.isolate_extraction is False and made.extract_spare is False


def test_defaults_are_the_registers_and_an_unset_folder_is_none(monkeypatch):
    for name in ("SUVERYN_MAX_PAGES", "SUVERYN_EXTRACT_TIMEOUT_S", "SUVERYN_EXTRACT_INBOX", "SUVERYN_MARK_BY_MEANING"):
        monkeypatch.delenv(name, raising=False)
    made = RagSettings.from_env()
    assert (made.max_pages, made.extract_timeout_s) == (limits.reader.document_pages, limits.reader.document_seconds)
    assert made.extract_inbox is None and made.mark_by_meaning == limits.reader.mark_by_meaning_share
    monkeypatch.setenv("SUVERYN_EXTRACT_INBOX", "")
    monkeypatch.setenv("SUVERYN_MARK_BY_MEANING", "0")
    made = RagSettings.from_env()
    assert made.extract_inbox is None and made.mark_by_meaning == 0  # 0: marking by meaning is off


def test_numbers_that_make_no_sense_stop_the_reader_and_the_databases_address_isnt_printed(monkeypatch):
    monkeypatch.setenv("SUVERYN_DATABASE_URL", "postgresql://suveryn:a-test-password@db/suveryn")
    assert "a-test-password" not in repr(RagSettings.from_env())
    for name, value in (("SUVERYN_MAX_PAGES", "0"), ("SUVERYN_EXTRACT_TIMEOUT_S", "-5"), ("SUVERYN_MARK_BY_MEANING", "7")):
        monkeypatch.setenv(name, value)
        with pytest.raises(ValueError, match=name) as stopped:
            RagSettings.from_env()
        assert "a-test-password" not in str(stopped.value)
        monkeypatch.delenv(name)


def test_the_reader_process_makes_its_settings_from_what_the_gateway_hands_it(tmp_path):
    handed = {"device": "cpu", "ocr_languages": "nld+fra", "ocr_jobs": 2, "work_dir": str(tmp_path)}
    made = reader_settings(handed)
    assert (made.device, made.ocr_jobs, made.work_dir, made.isolate_extraction) == ("cpu", 2, tmp_path, False)
    assert (made.max_pages, made.chunk_max_tokens) == (limits.reader.document_pages, limits.reader.passage_tokens)
    assert made.database_url == ""  # the reader never gets the database
    made = reader_settings({**handed, "max_pages": 40, "layout_batch_size": 2})
    assert (made.max_pages, made.layout_batch_size, made.table_batch_size) == (40, 2, limits.reader.table_batch_pages)

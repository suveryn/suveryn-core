"""dependency_audit.py: a tolerated advisory passes; any other advisory on the same package, or a version past the
entry, fails (suveryn-tracker#410)."""

import json

import dependency_audit


def report(tmp_path, version, *ids):
    path = tmp_path / "audit.json"
    vulns = [{"id": i, "fix_versions": [], "aliases": []} for i in ids]
    path.write_text(json.dumps({"dependencies": [{"name": "Pillow", "version": version, "vulns": vulns},
                                                 {"name": "numpy", "version": "2.5.3", "vulns": []}]}))
    return str(path)


def test_the_tolerated_advisory_passes(tmp_path):
    assert dependency_audit.main(report(tmp_path, "13.0.0", "CVE-2026-137940")) == 0


def test_another_advisory_on_the_same_package_fails(tmp_path, capsys):
    assert dependency_audit.main(report(tmp_path, "13.0.0", "CVE-2026-137940", "GHSA-xxxx-yyyy-zzzz")) == 1
    assert "GHSA-xxxx-yyyy-zzzz" in capsys.readouterr().out


def test_an_advisory_known_by_its_alias_is_tolerated(tmp_path):
    path = tmp_path / "audit.json"
    path.write_text(json.dumps({"dependencies": [{"name": "pillow", "version": "13.0.0", "vulns": [
        {"id": "GHSA-aaaa-bbbb-cccc", "aliases": ["CVE-2026-137940"], "fix_versions": []}]}]}))
    assert dependency_audit.main(str(path)) == 0


def test_a_version_past_the_entry_fails(tmp_path):
    assert dependency_audit.main(report(tmp_path, "13.1.0", "CVE-2026-137940")) == 1

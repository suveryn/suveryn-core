"""The gateway's settings that belong to no one store: where it listens, what it logs, where the appliance's services
leave their files. Each store's settings are beside the store (``AuthSettings``, ``CaseSettings`` and the others)."""

from pathlib import Path
from typing import Annotated

from pydantic import BeforeValidator
from suveryn_harness.settings import OnlyWhen1, Settings, env
from suveryn_limits import limits

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")


def _level(value):
    """A log level in any case; anything else is INFO, so a mistyped level never stops the gateway."""
    level = value.strip().upper() if isinstance(value, str) else value
    return level if level in LOG_LEVELS else "INFO"


class GatewaySettings(Settings):
    host: str = env("SUVERYN_HOST", "127.0.0.1")
    port: int = env("SUVERYN_PORT", 8000, ge=1, le=65535)
    log_level: Annotated[str, BeforeValidator(_level)] = env("SUVERYN_LOG_LEVEL", "INFO")
    work_dir: Path = env("SUVERYN_WORK_DIR", Path.home() / ".local" / "state" / "suveryn" / "work")
    database_url: str = env("SUVERYN_DATABASE_URL", "", repr=False)  # it holds a password: never printed
    api_docs: OnlyWhen1 = env("SUVERYN_API_DOCS", False)  # the interactive API pages: development only
    data_path: Path = env("SUVERYN_DATA_PATH", "/var/lib/suveryn")  # the data partition on an appliance


class RunSettings(Settings):
    """Playbook runs reading at once: per person, and in all."""

    per_person: int = env("SUVERYN_PLAYBOOK_RUNS_PER_USER", limits.run.per_person_runs, ge=0)
    at_once: int = env("SUVERYN_PLAYBOOK_RUNS", limits.run.at_once_runs, ge=0)


class ClockFiles(Settings):
    """Where the appliance's clock service takes requests and leaves its result."""

    requests: Path = env("SUVERYN_CLOCK_REQUESTS", "/run/suveryn/clock-requests")
    result: Path = env("SUVERYN_CLOCK_RESULT", "/var/lib/suveryn/clock/result.json")


class BackupFiles(Settings):
    """Where the appliance's backup service keeps its state and takes requests."""

    status: Path = env("SUVERYN_BACKUP_STATUS", "/var/lib/suveryn/backup/status.json")
    key_test_result: Path = env("SUVERYN_BACKUP_KEY_TEST_RESULT", "/var/lib/suveryn/backup/key-test.json")
    key_test_drop: Path = env("SUVERYN_BACKUP_KEY_TEST", "/run/suveryn/backup-key-test")
    settings: Path = env("SUVERYN_BACKUP_SETTINGS", "/etc/suveryn/backups.json")
    share_secret: Path = env("SUVERYN_BACKUP_SHARE_SECRET", "/etc/suveryn/backups-share.secret")
    requests: Path = env("SUVERYN_BACKUP_REQUESTS", "/run/suveryn/backup-requests")
    request_result: Path = env("SUVERYN_BACKUP_REQUEST_RESULT", "/var/lib/suveryn/backup/request-result.json")

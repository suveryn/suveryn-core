"""The calculator's arithmetic: LibreOffice Calc, the spreadsheet of the office suite the reader uses for old
Word files, a package of its own (the founder's choice, 30 December 2026, suveryn-tracker#403).

``compute`` gives formulas (``formula``: built by the server, never the model's text) to ``libreoffice`` in a process of
its own, with nothing of the gateway's environment but what it needs to start, and reads the values it answers.
``SUVERYN_CALCULATOR_WRAPPER`` is a command prefix for that process, as ``SUVERYN_EXTRACT_WRAPPER`` is for the reader's:
the appliance's sandbox. Each call is a fresh LibreOffice: nothing of one calculation is there for the next.
"""

import json
import logging
import os
import shlex
import subprocess
import sys
from datetime import date
from decimal import Decimal, InvalidOperation
from pathlib import Path

from suveryn_limits import limits

from . import libreoffice
from .config import CalculatorSettings

log = logging.getLogger(__name__)

# What the calculator's process gets of this one's environment: where programs are, the language of messages, and
# the folder the appliance's sandbox works in.
_KEPT = ("PATH", "LANG", "LC_ALL", "TMPDIR", "SUVERYN_EXTRACT_WORK_DIR")


class NoCalculator(Exception):
    """LibreOffice isn't there, can't run without a network, or gave no answer in time."""


class CantCompute(Exception):
    """LibreOffice computed the formula to an error: ``#DIV/0!``, ``#NUM!``, ``Err:502``."""


def compute(formulas: list[str]) -> list[Decimal | date | CantCompute]:
    """The value of each formula, or the error it computes to. Raises ``NoCalculator``."""
    settings = CalculatorSettings.from_env()
    command = [*shlex.split(settings.wrapper), sys.executable, "-I", str(Path(libreoffice.__file__))]
    request = {"formulas": formulas, "program": settings.program, "seconds": limits.answer.calculator_seconds,
               "check_seconds": limits.reader.sandbox_check_seconds}
    try:
        done = subprocess.run(command, input=json.dumps(request), capture_output=True, text=True, start_new_session=True,
                              env={k: v for k, v in os.environ.items() if k in _KEPT},
                              timeout=limits.answer.calculator_seconds + 2 * limits.reader.sandbox_check_seconds)
        answer = json.loads(done.stdout)
        if "values" not in answer:
            raise NoCalculator(str(answer.get("unavailable")))
        values = [_read(v) for v in answer["values"]]
        if len(values) != len(formulas):
            raise ValueError
    except NoCalculator as e:
        log.warning("the calculator can't run: %s", e)
        raise
    except (OSError, subprocess.SubprocessError, ValueError, AttributeError, TypeError, KeyError, InvalidOperation) as e:
        log.warning("the calculator gave no answer (%s)", type(e).__name__)  # never what was asked
        raise NoCalculator(type(e).__name__) from None
    return values


def _read(answer: dict) -> Decimal | date | CantCompute:
    if "date" in answer:
        try:
            return date.fromisoformat(answer["date"])
        except ValueError:
            return CantCompute("no such date")  # past the year 9999
    if "value" in answer:
        return Decimal(answer["value"])
    return CantCompute(answer["error"])

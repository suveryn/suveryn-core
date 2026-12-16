"""The fictional English agreement asked in the GPU round (english_agreement.py) reads, without a GPU, as written
6,507.11, also where an amount ends a clause (suveryn-tracker#379)."""

from suveryn_harness.values import decimal_style

import english_agreement


def test_the_agreements_figures_read_as_written_with_a_decimal_point():
    assert decimal_style("\n".join(text for _, text in english_agreement.CLAUSES)) == "point"


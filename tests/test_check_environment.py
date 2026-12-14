"""Exercise the environment check with fabricated RAIL redshift distributions."""

import sys
from pathlib import Path
from unittest.mock import Mock

import numpy as np
import pytest

from scripts import check_environment


@pytest.fixture
def rail_pdf(monkeypatch: pytest.MonkeyPatch) -> Mock:
    """Provide the density callable used by the RAIL environment check."""
    algorithms = Mock()
    som = algorithms.somoclu_som
    som.somoclu_informer.return_value = {"model": object()}
    distribution = Mock()
    som.somoclu_summarizer.return_value = {"single_NZ": distribution}
    monkeypatch.setitem(sys.modules, "rail.interactive.estimation.algos", algorithms)
    monkeypatch.setattr(check_environment, "version", lambda name: "test")
    return distribution.pdf


@pytest.mark.parametrize(
    "density",
    [
        np.zeros(401),
        np.full(401, np.nan),
        np.full(401, np.inf),
        np.full(401, np.finfo(float).max),
        np.r_[-0.01, np.ones(309), np.zeros(91)],
        np.ones(400),
        np.ones((2, 401)),
    ],
)
def test_rail_rejects_invalid_density(
    tmp_path: Path,
    rail_pdf: Mock,
    density: np.ndarray,
) -> None:
    """Invalid density values, shapes and integrals fail the environment check.

    Arguments
    ---------
    rail_pdf : unittest.mock.Mock
        Distribution callable returned by the fabricated RAIL summariser.
    density : numpy.ndarray
        Invalid density sampled on the check's redshift grid.
    """
    rail_pdf.return_value = density
    with pytest.raises(RuntimeError, match="density"):
        check_environment.check_rail(tmp_path)


def test_rail_accepts_valid_density(tmp_path: Path, rail_pdf: Mock) -> None:
    """A single density near the fabricated sample mean passes the check.

    Arguments
    ---------
    rail_pdf : unittest.mock.Mock
        Distribution callable returned by the fabricated RAIL summariser.
    """
    rail_pdf.return_value = np.zeros((1, 401))
    rail_pdf.return_value[0, 155] = 1.0
    assert "mean z 0.775" in check_environment.check_rail(tmp_path)

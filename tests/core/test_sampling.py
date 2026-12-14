"""Check the identifier hash that gives Diffsky its random index."""

import numpy as np

from manifoldcloud.core.sampling import uniform_from_id


def test_uniform_from_id_matches_known_hashes() -> None:
    """Identifier hashes match the reference values regardless of row order."""
    identifiers = np.array([0, 1, 2, 12345, 987654321012345, -1], dtype=np.int64)
    result = uniform_from_id(identifiers)
    assert result.dtype == np.float32
    assert np.all((result >= 0) & (result < 1))
    np.testing.assert_array_equal(uniform_from_id(identifiers[::-1]), result[::-1])
    np.testing.assert_array_equal(
        np.rint(result.astype(np.float64) * 2**24),
        [14819496, 9505325, 9918517, 2232706, 5985647, 14997873],
    )

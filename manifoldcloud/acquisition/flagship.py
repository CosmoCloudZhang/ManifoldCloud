"""Build Flagship extraction and count SQL in the CosmoHub Expert Mode syntax."""

import re
from collections.abc import Iterable, Mapping
from math import isfinite, pi, radians, sin
from types import SimpleNamespace

I_FLUX = "lsst_i_el_model3_ext"
I_MAG = f"-2.5 * log10({I_FLUX}) - 48.6"
KINDS = "kind IN (0, 1)"
# The two columns that identify a galaxy together. The build and the sample put the rows of a patch in their ascending order, halo_id first.
IDENTIFIERS = ("halo_id", "galaxy_id")
# Every count query measures these limits and adds the acquisition limit if absent.
COUNT_CUTS = (26.5, 25.5, 25.3, 24.5, 24.1)


def _identifier(name: str) -> str:
    """Validate a table or column name for use in Flagship SQL.

    Arguments
    ---------
    name : str
        Unquoted SQL identifier.

    Returns
    -------
    str
        The validated identifier.

    Raises
    ------
    ValueError
        The identifier contains a disallowed character or starts with a digit.
    """
    if not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", name):
        raise ValueError(f"Invalid Flagship SQL identifier: {name!r}")
    return name


def _number(value: float) -> str:
    """Format a finite SQL bound or magnitude cut.

    Arguments
    ---------
    value : float
        Sky coordinate in degrees or magnitude cut in mag.

    Returns
    -------
    str
        The numeric literal for the query.

    Raises
    ------
    ValueError
        The value is not finite.
    """
    if not isfinite(value):
        raise ValueError("Flagship SQL bounds and cuts must be finite")
    return str(value)


def _footprint(boxes: Iterable[Mapping[str, float] | SimpleNamespace]) -> str:
    """Combine the sky boxes into a SQL footprint.

    Arguments
    ---------
    boxes : Iterable[Mapping[str, float] | SimpleNamespace]
        Boxes with `ra_min`, `ra_max`, `dec_min` and `dec_max` in degrees.

    Returns
    -------
    str
        SQL predicate matching the union of the boxes, including lower bounds and excluding upper bounds.

    Raises
    ------
    ValueError
        No box was supplied or a box has invalid bounds.
    """
    clauses = []
    for box in boxes:
        fields = box if isinstance(box, Mapping) else vars(box)
        ra_min, ra_max, dec_min, dec_max = (
            fields[key] for key in ("ra_min", "ra_max", "dec_min", "dec_max")
        )
        if not 0 <= ra_min < ra_max <= 360 or not -90 <= dec_min < dec_max <= 90:
            raise ValueError(
                "Flagship box bounds must be ordered and within the sky coordinate ranges"
            )
        clauses.append(
            f"(ra_gal >= {_number(ra_min)} AND ra_gal < {_number(ra_max)}\n"
            f"    AND dec_gal >= {_number(dec_min)} AND dec_gal < {_number(dec_max)})"
        )
    if not clauses:
        raise ValueError("Supply at least one Flagship box")
    return clauses[0] if len(clauses) == 1 else "(" + "\n  OR ".join(clauses) + ")"


def box_area_deg2(box: Mapping[str, float] | SimpleNamespace) -> float:
    """Return the area of a sky box in square degrees.

    Arguments
    ---------
    box : Mapping[str, float] | SimpleNamespace
        Box with `ra_min`, `ra_max`, `dec_min` and `dec_max` in degrees.

    Returns
    -------
    float
        Solid angle between the two right ascensions and the two declinations, in square degrees.
    """
    fields = box if isinstance(box, Mapping) else vars(box)
    width = radians(fields["ra_max"] - fields["ra_min"])
    height = sin(radians(fields["dec_max"])) - sin(radians(fields["dec_min"]))
    return width * height * (180 / pi) ** 2


def flagship_box(config: SimpleNamespace, patch: int) -> SimpleNamespace:
    """Return the Flagship box for a configured Diffsky patch.

    Arguments
    ---------
    config : SimpleNamespace
        Settings with the Diffsky patches and Flagship boxes.
    patch : int
        Diffsky patch number.

    Returns
    -------
    SimpleNamespace
        Box with right ascension and declination bounds in degrees.

    Raises
    ------
    ValueError
        The patch is not configured or it has no Flagship box.
    """
    if patch not in config.diffsky.patches:
        raise ValueError(f"Patch {patch} is not in the settings.")
    boxes = getattr(config.flagship, "boxes", None)
    box = getattr(boxes, f"patch_{patch}", None)
    if box is None:
        raise ValueError(f"The settings have no Flagship box for patch {patch}.")
    return box


def build_data_query(
    table: str,
    columns: Iterable[str],
    boxes: Iterable[Mapping[str, float] | SimpleNamespace],
    *,
    i_limit: float = 26.5,
) -> str:
    """Select the requested intrinsic-photometry columns and the galaxy sample.

    Arguments
    ---------
    table : str
        Name of the Flagship table in CosmoHub.
    columns : Iterable[str]
        Distinct column names in the desired result order.
    boxes : Iterable[Mapping[str, float] | SimpleNamespace]
        Footprint boxes with right ascension and declination bounds in degrees.
    i_limit : float, default 26.5
        Exclusive upper limit on original i-band magnitude, in mag.

    Returns
    -------
    str
        SQL selecting galaxies with positive i-band flux inside the footprint and magnitude cut.

    Raises
    ------
    ValueError
        The identifiers, columns, footprint or magnitude cut are invalid.
    """
    names = [_identifier(column) for column in columns]
    if not names or len(set(names)) != len(names):
        raise ValueError("Select a nonempty list of distinct Flagship columns")
    selection = ",\n  ".join(names)
    return (
        f"SELECT\n  {selection}\nFROM {_identifier(table)}\n"
        f"WHERE {_footprint(boxes)}\n  AND {KINDS}\n  AND {I_FLUX} > 0\n"
        f"  AND {I_MAG} < {_number(i_limit)}\n"
    )


def count_cuts(i_limit: float) -> tuple[float, ...]:
    """Return the count limits including the acquisition limit, faintest first.

    Arguments
    ---------
    i_limit : float
        Exclusive upper limit on original i-band magnitude, in mag.

    Returns
    -------
    tuple[float, ...]
        Distinct count limits in descending magnitude order.
    """
    return tuple(sorted({*COUNT_CUTS, i_limit}, reverse=True))


def count_label(cut: float) -> str:
    """Return the count column name for an i-band magnitude limit.

    Arguments
    ---------
    cut : float
        Exclusive upper limit on original i-band magnitude, in mag.

    Returns
    -------
    str
        The n_i prefix followed by the SQL magnitude literal with its decimal point removed.

    Raises
    ------
    ValueError
        The magnitude limit is not finite.
    """
    return "n_i" + _number(cut).replace(".", "")


def build_count_query(
    table: str,
    boxes: Iterable[Mapping[str, float] | SimpleNamespace],
    i_limit: float,
) -> str:
    """Count all objects and galaxies, with and without each depth cut.

    Arguments
    ---------
    table : str
        Name of the Flagship table in CosmoHub.
    boxes : Iterable[Mapping[str, float] | SimpleNamespace]
        Footprint boxes with right ascension and declination bounds in degrees.
    i_limit : float
        Exclusive upper limit on original i-band magnitude, in mag.

    Returns
    -------
    str
        SQL returning one aggregate row with total counts and counts at each original i-band magnitude limit.

    Raises
    ------
    ValueError
        The table identifier, footprint or magnitude cut is invalid.
    """
    expressions = [
        "COUNT(*) AS n_all",
        f"SUM(CASE WHEN {KINDS} THEN 1 ELSE 0 END) AS n_kind_01",
    ]
    for cut in count_cuts(i_limit):
        label = count_label(cut)
        bright = f"{I_FLUX} > 0 AND {I_MAG} < {_number(cut)}"
        expressions.append(f"SUM(CASE WHEN {bright} THEN 1 ELSE 0 END) AS {label}")
        expressions.append(
            f"SUM(CASE WHEN {KINDS} AND {bright} THEN 1 ELSE 0 END) AS {label}_kind_01"
        )
    selection = ",\n  ".join(expressions)
    return (
        f"SELECT\n  {selection}\n"
        f"FROM {_identifier(table)}\n"
        f"WHERE {_footprint(boxes)}\n"
    )

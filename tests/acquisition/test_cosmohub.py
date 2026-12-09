"""Exercise the CosmoHub client and Flagship CLI with fabricated HTTP replies."""

import json
import logging
import traceback
from base64 import b64encode
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import pandas as pd
import pytest
import requests
import responses

from manifoldcloud.acquisition import fetch_flagship
from manifoldcloud.acquisition.cosmohub import CosmoHubClient, CosmoHubError
from manifoldcloud.acquisition.fetch_flagship import main
from manifoldcloud.acquisition.flagship import (
    box_area_deg2,
    build_count_query,
    count_cuts,
    count_label,
    flagship_box,
)
from manifoldcloud.core.config import load
from manifoldcloud.core.provenance import verified_entry

API = "https://api.cosmohub.pic.es"
EMAIL = "fake-reviewer@example.invalid"
PASSWORD = "fake-only-password-7e91"
TOKEN = "fake-session-token-8bd9"
ROTATED_TOKEN = "fake-rotated-token-9cf0"
RESULT_URL = f"{API}/results/fixture.parquet"
ENV = {"COSMOHUB_EMAIL": EMAIL, "COSMOHUB_PASSWORD": PASSWORD}
AUTHORIZATION = "Basic " + b64encode(f"{EMAIL}:{PASSWORD}".encode()).decode()


def _user_reply(*, token: str = TOKEN) -> None:
    """Register a successful sign-in reply that checks the Basic credentials.

    Arguments
    ---------
    token : str, default TOKEN
        Value for the reply's X-Token header.
    """
    def sign_in(request: requests.PreparedRequest) -> tuple[int, dict[str, str], str]:
        """Validate the sign-in request and issue the configured token.

        Arguments
        ---------
        request : requests.PreparedRequest
            Prepared sign-in request intercepted by responses.

        Returns
        -------
        tuple[int, dict[str, str], str]
            Status 200, the token header and an empty JSON object body.
        """
        assert request.headers["Authorization"] == AUTHORIZATION
        assert PASSWORD not in request.url
        return 200, {"X-Token": token}, "{}"
    
    responses.add_callback(responses.GET, f"{API}/user", callback=sign_in)


def _serve_query(result: Path) -> None:
    """Register replies for one successful query whose result is the given file.

    Arguments
    ---------
    result : Path
        Local file served as the fabricated query result.
    """
    responses.reset()
    _user_reply()
    responses.get(f"{API}/catalogs/syntax", json={"data": {"columns": []}})
    responses.post(f"{API}/queries", json={"id": 42})
    responses.get(
        f"{API}/queries",
        json=[{"id": 42, "status": "SUCCEEDED", "download_results": RESULT_URL}],
    )
    responses.get(
        RESULT_URL,
        body=result.read_bytes(),
        content_type="application/octet-stream",
    )


@pytest.fixture
def flagship_parquet(tmp_path: Path) -> tuple[Path, pd.DataFrame]:
    """Create the one-row Flagship table used by the fabricated downloads.

    Arguments
    ---------
    tmp_path : Path
        Temporary output directory supplied by pytest.

    Returns
    -------
    tuple[Path, pandas.DataFrame]
        Path to the Parquet file and the corresponding one-row table.
    """
    config = load()
    table = pd.DataFrame({name: [1] for name in config.flagship.columns})
    table["ra_gal"] = 195.0
    table["dec_gal"] = 78.0
    table["lsst_i_el_model3_ext"] = 1e-29
    path = tmp_path / "downloaded.parquet"
    table.to_parquet(path, index=False)
    return path, table


@responses.activate
def test_sign_in_rejects_failed_exchange_without_echoing_supplied_data() -> None:
    """A failed sign-in raises an HTTP error with no credentials in its traceback."""
    responses.get(f"{API}/user", status=401, body=f"Rejected {EMAIL} {PASSWORD}")
    with CosmoHubClient() as client:
        with pytest.raises(CosmoHubError) as error:
            client.sign_in(EMAIL, PASSWORD)
    assert error.value.status_code == 401
    formatted = "".join(traceback.format_exception(error.value))
    assert EMAIL not in formatted
    assert PASSWORD not in formatted
    assert AUTHORIZATION not in formatted


@responses.activate
def test_sign_in_and_rotation_use_only_the_expected_credentials() -> None:
    """Sign-in uses Basic credentials and API calls use the latest session token."""
    _user_reply()
    
    def catalogue(request: requests.PreparedRequest) -> tuple[int, dict[str, str], str]:
        """Check the sign-in token and issue its replacement.

        Arguments
        ---------
        request : requests.PreparedRequest
            Intercepted catalogue metadata request carrying the initial token.

        Returns
        -------
        tuple[int, dict[str, str], str]
            Status 200, the replacement token header and the catalogue JSON body.
        """
        assert request.headers["Authorization"] == f"Token {TOKEN}"
        return 200, {"X-Token": ROTATED_TOKEN}, "{\"id\": 353, \"columns\": []}"
    
    def syntax(request: requests.PreparedRequest) -> tuple[int, dict[str, str], str]:
        """Check that the syntax request carries the replacement token and the SQL.

        Arguments
        ---------
        request : requests.PreparedRequest
            Intercepted syntax check with the query in its URL parameters.

        Returns
        -------
        tuple[int, dict[str, str], str]
            Status 200, no additional headers and an empty JSON object body.
        """
        assert request.headers["Authorization"] == f"Token {ROTATED_TOKEN}"
        assert parse_qs(urlsplit(request.url).query) == {"sql": ["SELECT galaxy_id"]}
        return 200, {}, "{}"
    
    responses.add_callback(responses.GET, f"{API}/catalogs/353", callback=catalogue)
    responses.add_callback(responses.GET, f"{API}/catalogs/syntax", callback=syntax)
    with CosmoHubClient() as client:
        client.sign_in(EMAIL, PASSWORD)
        assert client.catalog_metadata(353)["id"] == 353
        client.check_syntax("SELECT galaxy_id")


@responses.activate
def test_syntax_check_reads_the_replies_cosmohub_gives() -> None:
    """The syntax check accepts a valid reply and omits the body of a rejection."""
    _user_reply()
    responses.get(
        f"{API}/catalogs/syntax",
        json={"data": {"columns": [{"name": "galaxy_id"}]}},
    )
    responses.get(
        f"{API}/catalogs/syntax",
        json={"error": {"message": f"no such column near {PASSWORD}"}},
    )
    with CosmoHubClient() as client:
        client.sign_in(EMAIL, PASSWORD)
        assert "data" in client.check_syntax("SELECT galaxy_id")
        with pytest.raises(CosmoHubError, match="rejected the query syntax") as error:
            client.check_syntax("SELECT nothing")
    assert PASSWORD not in str(error.value)


@pytest.mark.parametrize("status", ["FAILED", "CANCELLED"])
@responses.activate
def test_poll_raises_on_unsuccessful_terminal_state(status: str) -> None:
    """Polling reports unsuccessful terminal states without exposing the reply body.

    Arguments
    ---------
    status : str
        Unsuccessful status code returned by the query endpoint.
    """
    _user_reply()
    responses.get(
        f"{API}/queries",
        json=[{"id": 42, "status": status, "error": PASSWORD}],
    )
    with CosmoHubClient() as client:
        client.sign_in(EMAIL, PASSWORD)
        with pytest.raises(CosmoHubError, match=status) as error:
            client.poll(42, interval=0)
    assert PASSWORD not in str(error.value)


@responses.activate
def test_a_download_redirected_to_another_host_drops_the_token(tmp_path: Path) -> None:
    """The client downloads a redirected result without forwarding its token."""
    _user_reply()
    external = "https://storage.example.invalid/result.parquet"
    
    def redirect(request: requests.PreparedRequest) -> tuple[int, dict[str, str], str]:
        """Check API authentication and redirect the result to the storage host.

        Arguments
        ---------
        request : requests.PreparedRequest
            Intercepted result request sent to the CosmoHub origin.

        Returns
        -------
        tuple[int, dict[str, str], str]
            Status 302, Location header and empty response text.
        """
        assert request.headers["Authorization"] == f"Token {TOKEN}"
        return 302, {"Location": external}, ""
    
    def result(request: requests.PreparedRequest) -> tuple[int, dict[str, str], bytes]:
        """Check the storage request for leaked credentials and serve the result.

        Arguments
        ---------
        request : requests.PreparedRequest
            Intercepted result request sent to the storage host.

        Returns
        -------
        tuple[int, dict[str, str], bytes]
            Status 200, binary content type and fabricated data bytes.
        """
        assert "Authorization" not in request.headers
        assert "X-Token" not in request.headers
        return 200, {"Content-Type": "application/octet-stream"}, b"mock result"
    
    responses.add_callback(responses.GET, RESULT_URL, callback=redirect)
    responses.add_callback(responses.GET, external, callback=result)
    destination = tmp_path / "result.parquet"
    with CosmoHubClient() as client:
        client.sign_in(EMAIL, PASSWORD)
        client.download(RESULT_URL, destination)
    assert destination.read_bytes() == b"mock result"


@responses.activate
def test_mocked_cli_api_flow_keeps_credentials_out_of_artifacts_and_errors(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
    capsys: pytest.CaptureFixture[str],
    caplog: pytest.LogCaptureFixture,
) -> None:
    """The CLI records data and SQL without leaking credentials to files or diagnostics.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Local Parquet file served by the fabricated reply and its expected table.
    """
    source, table = flagship_parquet
    _user_reply()
    responses.get(f"{API}/catalogs/syntax", json={})
    
    def submit(request: requests.PreparedRequest) -> tuple[int, dict[str, str], str]:
        """Check the submitted SQL and return a query ID and token rotation.

        Arguments
        ---------
        request : requests.PreparedRequest
            Intercepted query submission with its requested format and SQL body.

        Returns
        -------
        tuple[int, dict[str, str], str]
            Status 200, replacement token header and JSON query identifier.
        """
        assert request.headers["Authorization"] == f"Token {TOKEN}"
        payload = json.loads(request.body)
        assert payload["format"] == "parquet"
        assert "SELECT" in payload["sql"]
        return 200, {"X-Token": ROTATED_TOKEN}, "{\"id\": 42}"
    
    responses.add_callback(responses.POST, f"{API}/queries", callback=submit)
    for status in ("PENDING", "PROCESSING", "SUCCEEDED"):
        query = {"id": 42, "status": status}
        if status == "SUCCEEDED":
            query["download_results"] = RESULT_URL
        authorization = responses.matchers.header_matcher(
            {"Authorization": f"Token {ROTATED_TOKEN}"},
        )
        responses.get(f"{API}/queries", json=[query], match=(authorization,))
    responses.get(
        RESULT_URL,
        body=source.read_bytes(),
        content_type="application/octet-stream",
    )
    
    # Fetch and verify the stored catalogue and its provenance entries.
    data = tmp_path / "data"
    data.mkdir()
    args = ["--data-root", str(data), "--patch", "14"]
    with caplog.at_level(logging.DEBUG):
        main([*args, "--fetch", "--poll-interval", "0"], environ=ENV.copy())
    raw = data / "raw" / "flagship2" / "patch_14"
    output = raw / "flagship.parquet"
    pd.testing.assert_frame_equal(pd.read_parquet(output), table)
    assert verified_entry(raw / "manifest.json", output)["row_count"] == len(table)
    assert (raw / "query.sql").is_file()
    
    # Fail the next sign-in and inspect the captured output and stored files.
    responses.replace(
        responses.GET,
        f"{API}/user",
        status=403,
        body=f"Forbidden {PASSWORD} {TOKEN}",
    )
    with pytest.raises(SystemExit) as error:
        main([*args, "--fetch", "--resume", "42"], environ=ENV.copy())
    assert error.value.code == 1
    stdout, stderr = capsys.readouterr()
    trace = "".join(traceback.format_exception(error.value))
    captured = [stdout.encode(), stderr.encode(), caplog.text.encode(), trace.encode()]
    captured.extend(path.read_bytes() for path in tmp_path.rglob("*") if path.is_file())
    for secret in (EMAIL, PASSWORD, TOKEN, ROTATED_TOKEN, AUTHORIZATION):
        assert all(secret.encode() not in content for content in captured)


@responses.activate
def test_a_result_that_is_not_the_requested_table_is_refused(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """A count request rejects a result with the catalogue schema and leaves only SQL.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Local Parquet file with catalogue columns and the table it contains.
    """
    source, _ = flagship_parquet
    _serve_query(source)
    data = tmp_path / "data"
    data.mkdir()
    with pytest.raises(SystemExit) as error:
        main(
            [
                "--data-root",
                str(data),
                "--check",
                "--patch",
                "14",
                "--poll-interval",
                "0",
            ],
            environ=ENV.copy(),
        )
    assert error.value.code == 1
    assert "missing required columns" in capsys.readouterr().err
    raw = data / "raw" / "flagship2" / "patch_14"
    assert (raw / "count_query.sql").is_file()
    assert not list(raw.glob("*.parquet*"))  # Includes temporary Parquet copies.


@pytest.mark.parametrize(
    "options",
    [
        [],
        ["--resume", "42"],
        ["--refresh"],
        ["--check", "--fetch"],
        ["--fetch", "--verify"],
        ["--verify", "--resume", "42"],
        ["--columns", "--refresh"],
        ["--verify", "--patch", "99"],
        ["--fetch", "--resume", "42"],
    ],
)
def test_the_command_rejects_invalid_combinations_of_options(
    tmp_path: Path,
    options: list[str],
) -> None:
    """The CLI exits with status 2 when options omit or conflict with an action.

    Arguments
    ---------
    options : list[str]
        Command arguments forming an invalid combination.
    """
    with pytest.raises(SystemExit) as error:
        main(["--data-root", str(tmp_path), *options], environ=ENV.copy())
    assert error.value.code == 2


def test_the_command_stops_at_a_box_of_another_area(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The footprint accepts both boxes and identifies a patch with another area."""
    config = load()
    assert fetch_flagship.check_footprint(config) == pytest.approx(64.457784, abs=1e-6)
    config.flagship.boxes.patch_13.ra_min = 151.0
    with pytest.raises(ValueError, match=r"box for patch 13 covers .*is 32\.2289"):
        fetch_flagship.check_footprint(config)
    
    # The command reports it on one line before it looks at any file or signs in.
    monkeypatch.setattr(fetch_flagship, "load", lambda: config)
    with pytest.raises(SystemExit) as error:
        main(["--data-root", str(tmp_path), "--verify"], environ={})
    assert error.value.code == 1
    message = capsys.readouterr().err
    assert len(message.splitlines()) == 1
    assert "Both catalogues must cover the same sky" in message
    assert not list(tmp_path.iterdir())


def test_the_footprint_checks_the_combined_area_of_the_boxes() -> None:
    """The sum must meet the area tolerance even when the separate boxes meet it."""
    config = load()
    config.diffsky.area_deg2 = fetch_flagship.check_footprint(config) + 0.0015
    with pytest.raises(ValueError, match=r"The Flagship boxes cover 64\.4578 deg\^2"):
        fetch_flagship.check_footprint(config)


def test_the_footprint_refuses_boxes_that_overlap_in_an_area() -> None:
    """Two boxes that share an edge are accepted, and two of the right areas that overlap in right ascension and declination are refused."""
    config = load()
    box = config.flagship.boxes.patch_13
    
    # The default boxes share the edge at 180 degrees and the same declinations.
    assert box.ra_max == config.flagship.boxes.patch_14.ra_min == 180.0
    area = fetch_flagship.check_footprint(config)
    
    # Move the second box by ten degrees into the first without changing its area.
    box.ra_min += 10.0
    box.ra_max += 10.0
    with pytest.raises(ValueError) as error:
        fetch_flagship.check_footprint(config)
    assert str(error.value) == (
        "The Flagship boxes of patches 14 and 13 overlap. Both catalogues must cover "
        "each part of the sky once: correct config/default.toml."
    )
    
    # The same right ascensions at the opposite declinations cover other sky.
    box.dec_min, box.dec_max = -box.dec_max, -box.dec_min
    assert fetch_flagship.check_footprint(config) == pytest.approx(area)


def test_verify_defaults_to_all_patches_in_settings_order(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The CLI passes each configured patch and its folder to offline verification."""
    calls: list[tuple[int, Path]] = []
    
    def record_verify(_config: SimpleNamespace, folder: Path, patch: int) -> None:
        """Record the patch and the folder selected for verification."""
        calls.append((patch, folder))
    
    monkeypatch.setattr(fetch_flagship, "verify", record_verify)
    main(["--verify", "--data-root", str(tmp_path)])
    raw = tmp_path / "raw" / "flagship2"
    assert calls == [(14, raw / "patch_14"), (13, raw / "patch_13")]


@pytest.mark.parametrize("missing", [False, True])
@responses.activate
def test_columns_compares_the_request_with_the_catalogue_metadata(
    tmp_path: Path,
    missing: bool,
) -> None:
    """The columns action writes metadata only when it contains every requested column.

    Arguments
    ---------
    missing : bool
        Whether to omit the first configured column from the fabricated catalogue metadata.
    """
    columns = load().flagship.columns
    requested = columns[1:] if missing else columns
    _user_reply()
    metadata = {"id": 353, "columns": [{"name": name} for name in requested]}
    responses.get(f"{API}/catalogs/353", json=metadata)
    args = ["--columns", "--data-root", str(tmp_path), "--patch", "14"]
    if missing:
        with pytest.raises(SystemExit) as error:
            main(args, environ=ENV.copy())
        assert error.value.code == 1
    else:
        main(args, environ=ENV.copy())
        raw = tmp_path / "raw" / "flagship2" / "patch_14"
        assert json.loads((raw / "catalog_metadata.json").read_text()) == metadata


def _acquire(
    tmp_path: Path,
    data: Path,
    catalogue: pd.DataFrame,
    count_row: dict[str, int],
    patch: int = 14,
) -> SimpleNamespace:
    """Run the count query and the data query against fabricated replies.

    Arguments
    ---------
    tmp_path : Path
        Temporary folder for Parquet files served by the fabricated download.
    data : Path
        Data root where the CLI publishes both results.
    catalogue : pandas.DataFrame
        Table returned by the fabricated data query.
    count_row : dict[str, int]
        Values to place in the count row, keyed by count column name. Other counts default to zero.
    patch : int, default 14
        Diffsky patch number of the box to query.

    Returns
    -------
    types.SimpleNamespace
        Project settings used for later checks against the stored results.
    """
    config = load()
    cuts = count_cuts(config.cuts.preselection_i)
    labels = [count_label(cut) for cut in cuts]
    counts = {
        name: [0]
        for name in [
            "n_all",
            "n_kind_01",
            *labels,
            *(f"{label}_kind_01" for label in labels),
        ]
    }
    counts.update({name: [value] for name, value in count_row.items()})
    for name, table, step in (
        ("counts", pd.DataFrame(counts), "--check"),
        ("rows", catalogue, "--fetch"),
    ):
        path = tmp_path / f"{name}.parquet"
        table.to_parquet(path, index=False)
        _serve_query(path)
        main(
            [
                "--data-root",
                str(data),
                step,
                "--patch",
                str(patch),
                "--poll-interval",
                "0",
            ],
            environ=ENV.copy(),
        )
    return config


@responses.activate
def test_a_stored_result_is_not_queried_again(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The CLI reuses verified results, refreshes on request and treats changed SQL as stale.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Fabricated Flagship result and the corresponding one-row galaxy table.
    """
    _, row = flagship_parquet
    row["kind"] = 0
    data = tmp_path / "data"
    data.mkdir()
    config = _acquire(tmp_path, data, row, {"n_i265_kind_01": 1})
    folder = fetch_flagship.flagship_folder(data, config, 14)
    capsys.readouterr()
    # Remove all fabricated replies so a sign-in attempt would fail.
    responses.reset()
    for step, name in (("--check", "count result"), ("--fetch", "catalogue")):
        main(["--data-root", str(data), step, "--patch", "14"], environ={})
        text = capsys.readouterr().out
        assert f"The Flagship {name} is already stored" in text
        assert ("The data query will return 1 rows." in text) == (step == "--check")
    assert not responses.calls
    
    # An explicit refresh submits a new query.
    _serve_query(tmp_path / "rows.parquet")
    main(
        [
            "--data-root",
            str(data),
            "--fetch",
            "--patch",
            "14",
            "--refresh",
            "--poll-interval",
            "0",
        ],
        environ=ENV.copy(),
    )
    assert "Submitted CosmoHub query 42" in capsys.readouterr().out
    
    assert fetch_flagship._stored(config, folder, 14, False)
    with monkeypatch.context() as patch:  # Change the query described by the settings.
        patch.setattr(fetch_flagship, "_query", lambda config, patch, count: "SELECT 1")
        assert not fetch_flagship._stored(config, folder, 14, False)
    # Simulate interruption after the query is saved.
    fetch_flagship._save_query(config, folder, 14, "test", False)
    assert not fetch_flagship._stored(config, folder, 14, False)


@responses.activate
def test_query_is_current_follows_the_settings_and_the_order_of_the_records(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
) -> None:
    """The stored query is current after a fetch, and not after the limit changes or the SQL is recorded after its result.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Fabricated Flagship result and the corresponding one-row galaxy table.
    """
    _, row = flagship_parquet
    row["kind"] = 0
    data = tmp_path / "data"
    data.mkdir()
    config = _acquire(tmp_path, data, row, {"n_i265_kind_01": 1})
    folder = fetch_flagship.flagship_folder(data, config, 14)
    for count in (False, True):
        assert fetch_flagship.query_is_current(config, folder, 14, count)
        assert fetch_flagship._stored(config, folder, 14, count)
    assert fetch_flagship.query_is_current(config, folder, 14)
    
    # Another acquisition limit gives another query of both kinds.
    changed = deepcopy(config)
    changed.cuts.preselection_i = 26.0
    for count in (False, True):
        assert not fetch_flagship.query_is_current(changed, folder, 14, count)
        assert not fetch_flagship._stored(changed, folder, 14, count)
    
    # The result file is not read: without it the query stays current and the result is not stored.
    (folder / "flagship.parquet").unlink()
    assert fetch_flagship.query_is_current(config, folder, 14)
    assert not fetch_flagship._stored(config, folder, 14, False)
    
    # The same SQL recorded again is newer than the record of its result.
    fetch_flagship._save_query(config, folder, 14, "test", False)
    assert not fetch_flagship.query_is_current(config, folder, 14)
    assert fetch_flagship.query_is_current(config, folder, 14, count=True)
    
    # Without a manifest nothing is current.
    assert not fetch_flagship.query_is_current(config, tmp_path / "absent", 14)


def test_count_query_includes_the_configured_acquisition_limit() -> None:
    """The count request and its required columns include a non-default limit."""
    config = load()
    config.cuts.preselection_i = 26.0
    assert count_cuts(26.0) == (26.5, 26.0, 25.5, 25.3, 24.5, 24.1)
    columns = fetch_flagship._required_columns(config, count=True)
    assert len(columns) == 14
    assert "n_i260_kind_01" in columns
    
    # Check that the generated request counts both populations at the new limit.
    sql = fetch_flagship._query(config, 14, count=True)
    assert sql == build_count_query(
        config.flagship.table, [flagship_box(config, 14)], 26.0
    )
    assert "< 26.0 THEN 1 ELSE 0 END) AS n_i260," in sql
    assert "AS n_i260_kind_01" in sql


@responses.activate
def test_check_signs_in_once_for_both_patches_and_reuses_stored_counts(
    tmp_path: Path,
) -> None:
    """The two-patch count check signs in once and reads verified results offline later."""
    config = load()
    columns = fetch_flagship._required_columns(config, count=True)
    counts = pd.DataFrame({column: [1] for column in columns})
    reply = tmp_path / "counts.parquet"
    counts.to_parquet(reply, index=False)
    _serve_query(reply)
    data = tmp_path / "data"
    data.mkdir()
    args = ["--check", "--data-root", str(data), "--poll-interval", "0"]
    main(args, environ=ENV.copy())
    requests_made = [
        (call.request.method, urlsplit(call.request.url).path)
        for call in responses.calls
    ]
    assert requests_made.count(("GET", "/user")) == 1
    assert requests_made.count(("POST", "/queries")) == 2
    for patch in (14, 13):
        folder = fetch_flagship.flagship_folder(data, config, patch)
        output = folder / "counts.parquet"
        pd.testing.assert_frame_equal(pd.read_parquet(output), counts)
        assert verified_entry(folder / "manifest.json", output) is not None
    
    # A cached check needs neither replies nor credentials.
    responses.reset()
    main(args, environ={})
    assert not responses.calls


@responses.activate
def test_counts_and_verify_use_the_selected_patch_area(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """The count check and offline verification use only the selected patch and its area.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Fabricated Flagship result with the galaxy row used to build the catalogue.
    """
    _, row = flagship_parquet
    row["kind"] = 0
    row["ra_gal"] = 165.0
    catalogue = pd.concat([row] * 4, ignore_index=True)
    # Set three i magnitudes to 23.9 and one to 25.2.
    catalogue["lsst_i_el_model3_ext"] = [1e-29, 1e-29, 1e-29, 3e-30]
    data = tmp_path / "data"
    data.mkdir()
    config = _acquire(
        tmp_path,
        data,
        catalogue,
        {"n_i265_kind_01": 4, "n_i253_kind_01": 4},
        patch=13,
    )
    text = capsys.readouterr().out
    assert "n_i265_kind_01: 4" in text and "The data query will return 4 rows." in text
    assert "This differs by more than 10%" in text  # The real catalogue is much denser.
    folder = fetch_flagship.flagship_folder(data, config, 13)
    assert not fetch_flagship.flagship_folder(data, config, 14).exists()
    for query in ("count_query.sql", "query.sql"):
        assert "ra_gal >= 150.0 AND ra_gal < 180.0" in (folder / query).read_text()
    
    # Run both density checks with no responses registered.
    responses.reset()
    density = 4 / box_area_deg2(flagship_box(config, 13))
    monkeypatch.setattr(fetch_flagship, "REFERENCE_DENSITY", density)
    args = ["--data-root", str(data), "--patch", "13"]
    main([*args, "--check"], environ={})
    text = capsys.readouterr().out
    assert "(+0.0% against the reference" in text
    assert "This differs by more than 10%" not in text
    main([*args, "--verify"])
    assert "Flagship acquisition verified." in capsys.readouterr().out
    result = fetch_flagship.verify(config, folder, 13)
    assert result["rows"] == result["bright_rows"] == 4
    assert result["density"] == pytest.approx(density)
    assert 25.1 < result["faintest_i"] < 25.3
    
    monkeypatch.setattr(fetch_flagship, "REFERENCE_DENSITY", 2 * density)
    with pytest.raises(
        ValueError,
        match="density differs from the reference by more than 10%",
    ):
        fetch_flagship.verify(config, folder, 13)
    assert not responses.calls


@responses.activate
def test_a_limit_brighter_than_the_reference_cut_leaves_the_density_out_of_verify(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    """At an acquisition limit of 25.0 the count check still compares the density of the count query with the reference, and the verification of the stored rows compares none, says so and passes.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Fabricated Flagship result with the galaxy row used to build the catalogue.
    """
    config = load()
    config.cuts.preselection_i = 25.0
    monkeypatch.setattr(fetch_flagship, "load", lambda: config)
    _, row = flagship_parquet
    row["kind"] = 0
    data = tmp_path / "data"
    data.mkdir()
    
    # The count query measures i < 25.3 on the whole box, here just above the reference density.
    area = box_area_deg2(flagship_box(config, 14))
    bright = int(fetch_flagship.REFERENCE_DENSITY * area) + 1
    counts = {"n_i250": 1, "n_i250_kind_01": 1, "n_i253_kind_01": bright}
    _acquire(tmp_path, data, row, counts)
    compared = (
        "Density at i < 25.3: 192,700 per deg^2 (+0.0% against the reference 192,700)"
    )
    left_out = (
        "Density at i < 25.3: not compared, because the acquisition limit i < 25.0 "
        "is brighter."
    )
    text = capsys.readouterr().out
    assert text.count(compared) == 1 and "The data query will return 1 rows." in text
    assert left_out not in text and "This differs by more than" not in text
    
    # The stored count check says the same without a reply.
    responses.reset()
    args = ["--data-root", str(data), "--patch", "14"]
    main([*args, "--check"], environ={})
    text = capsys.readouterr().out
    assert text.count(compared) == 1 and left_out not in text
    
    # The verification counts the stored rows, which end at 25.0, and compares no density.
    main([*args, "--verify"])
    text = capsys.readouterr().out
    assert text.count(left_out) == 1 and "against the reference" not in text
    assert text.endswith("Flagship acquisition verified.\n")
    folder = fetch_flagship.flagship_folder(data, config, 14)
    result = fetch_flagship.verify(config, folder, 14)
    assert result["density_ratio"] is None
    assert result["rows"] == result["bright_rows"] == 1
    assert result["density"] == pytest.approx(1 / area)
    assert 1 / area < 0.1 * fetch_flagship.REFERENCE_DENSITY
    assert not responses.calls
    
    # A count far from the reference is still reported by the count check at this limit.
    capsys.readouterr()
    far = tmp_path / "far_counts.parquet"
    pd.read_parquet(folder / "counts.parquet").assign(n_i253_kind_01=1).to_parquet(far)
    fetch_flagship.report_counts(config, far, 14)
    text = capsys.readouterr().out
    assert left_out not in text and "(-100.0% against the reference 192,700)" in text
    assert "This differs by more than 10%" in text


@pytest.mark.parametrize(
    "change, message",
    [
        ({"count": 5}, "count query found 5"),
        ({"ra_gal": 240.0}, "outside the box"),
        ({"kind": 2}, "not galaxies"),
        ({"lsst_i_el_model3_ext": 1e-31}, "fail the acquisition limit i < 26.5"),
        ({"lsst_i_el_model3_ext": 0.0}, "without a positive i-band flux"),
    ],
)
@responses.activate
def test_verify_names_the_failed_check(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
    change: dict[str, int | float],
    message: str,
) -> None:
    """Offline verification identifies which catalogue condition fails.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Fabricated Flagship result with the galaxy row used to build the catalogue.
    change : dict[str, int | float]
        Field and replacement value that cause verification to fail, using count for the count-query result.
    message : str
        Expected text in the verification error.
    """
    _, row = flagship_parquet
    row["kind"] = 0
    catalogue = pd.concat([row] * 2, ignore_index=True)
    for column, value in change.items():
        if column != "count":
            catalogue.loc[1, column] = value
    data = tmp_path / "data"
    data.mkdir()
    config = _acquire(
        tmp_path,
        data,
        catalogue,
        {"n_i265_kind_01": change.get("count", 2)},
    )
    folder = fetch_flagship.flagship_folder(data, config, 14)
    with pytest.raises(ValueError, match=message):
        fetch_flagship.verify(config, folder, 14)


@responses.activate
def test_verify_ties_the_stored_sql_to_the_settings(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offline verification requires SQL files matching the configured queries.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Fabricated Flagship result with the galaxy row used to build the catalogue.
    """
    _, row = flagship_parquet
    row["kind"] = 0
    data = tmp_path / "data"
    data.mkdir()
    config = _acquire(tmp_path, data, row, {"n_i265_kind_01": 1})
    folder = fetch_flagship.flagship_folder(data, config, 14)
    monkeypatch.setattr(
        fetch_flagship,
        "REFERENCE_DENSITY",
        1 / box_area_deg2(flagship_box(config, 14)),
    )
    fetch_flagship.verify(config, folder, 14)
    
    # Change the configured data query after the files have been acquired.
    build = fetch_flagship._query
    monkeypatch.setattr(
        fetch_flagship,
        "_query",
        lambda cfg, patch, count: build(cfg, patch, count) + ("" if count else " "),
    )
    with pytest.raises(
        ValueError,
        match="data query is missing or differs from the query that the settings",
    ):
        fetch_flagship.verify(config, folder, 14)
    (folder / "count_query.sql").unlink()
    with pytest.raises(ValueError, match="count query is missing or differs"):
        fetch_flagship.verify(config, folder, 14)


@responses.activate
def test_verify_refuses_a_result_older_than_its_query(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Offline verification requires a result from the most recent saved query.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Fabricated Flagship result with the galaxy row used to build the catalogue.
    """
    _, row = flagship_parquet
    row["kind"] = 0
    data = tmp_path / "data"
    data.mkdir()
    config = _acquire(tmp_path, data, row, {"n_i265_kind_01": 1})
    folder = fetch_flagship.flagship_folder(data, config, 14)
    monkeypatch.setattr(
        fetch_flagship,
        "REFERENCE_DENSITY",
        1 / box_area_deg2(flagship_box(config, 14)),
    )
    fetch_flagship.verify(config, folder, 14)
    
    # Save the same SQL again without storing a fresh result.
    fetch_flagship._save_query(config, folder, 14, "test", count=False)
    with pytest.raises(
        ValueError,
        match=r"data query is newer than its result.*Run --fetch again",
    ):
        fetch_flagship.verify(config, folder, 14)


@responses.activate
def test_verify_tells_a_missing_file_from_a_changed_one(
    tmp_path: Path,
    flagship_parquet: tuple[Path, pd.DataFrame],
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Offline verification distinguishes an absent file and a checksum mismatch.

    Arguments
    ---------
    flagship_parquet : tuple[Path, pandas.DataFrame]
        Fabricated Flagship result with the galaxy row used to build the catalogue.
    """
    with pytest.raises(SystemExit) as error:
        main(["--verify", "--data-root", str(tmp_path), "--patch", "14"])
    assert error.value.code == 1
    assert "count result has not been acquired yet" in capsys.readouterr().err
    
    # Acquire the catalogue before simulating a missing file and a corrupted file.
    _, row = flagship_parquet
    row["kind"] = 0
    data = tmp_path / "data"
    data.mkdir()
    config = _acquire(tmp_path, data, row, {"n_i265_kind_01": 1})
    folder = fetch_flagship.flagship_folder(data, config, 14)
    (folder / "flagship.parquet").unlink()
    with pytest.raises(ValueError, match="catalogue has not been acquired yet"):
        fetch_flagship.verify(config, folder, 14)
    (folder / "counts.parquet").chmod(0o600)
    (folder / "counts.parquet").write_bytes(b"changed")
    with pytest.raises(
        ValueError,
        match="count result has no manifest record or differs",
    ):
        fetch_flagship.verify(config, folder, 14)

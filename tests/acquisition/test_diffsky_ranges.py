"""Exercise the Diffsky range reader against a fabricated shell on loopback."""

import asyncio
import socket
from collections.abc import Iterator
from concurrent.futures import Future, ThreadPoolExecutor
from pathlib import Path

import h5py
import numpy as np
import pandas as pd
import pytest
from aiohttp import web

from manifoldcloud.acquisition.diffsky import TransferBudget, open_file, read_columns

COLUMNS = ("gal_id", "ra", "dec", "redshift_true", "lsst_i_unlensed", "p_merge")


@pytest.fixture
def range_shell(tmp_path: Path) -> Path:
    """Write a 120,000-row shell with both contiguous and compressed datasets."""
    path = tmp_path / "shell.hdf5"
    ids = np.arange(120_000, dtype=np.int64)
    with h5py.File(path, "w") as file:
        file.create_group("metadata")
        data = file.create_group("data")
        data.create_dataset("gal_id", data=ids)
        data.create_dataset("ra_nfw", data=195.0 + ids / 120_000)
        data.create_dataset("dec_nfw", data=78.0 + ids / 120_000)
        data.create_dataset("redshift_true", data=ids / 120_000)
        mags = data.create_group("unlensed_magnitudes")
        mags.create_dataset("lsst_i", data=20.0 + ids / 120_000)
        data.create_dataset(
            "p_merge",
            data=(ids % 100).astype(np.float32) / 100,
            chunks=(16_384,),
            compression="gzip",
        )
        
        # Give each unrequested dataset a separate allocation in the file.
        unused = ids.astype(np.float32)
        for index in range(30):
            data.create_dataset(f"unused_{index}", data=unused)
    return path


@pytest.fixture
def range_server(
    range_shell: Path,
    request: pytest.FixtureRequest,
) -> Iterator[str]:
    """Serve the shell on loopback with correct, whole or shifted range replies.

    Arguments
    ---------
    range_shell : pathlib.Path
        Fabricated Diffsky shell to serve.

    Yields
    ------
    str
        HTTP address of the fabricated shell on the bound loopback port.
    """
    content = range_shell.read_bytes()
    size = len(content)
    mode = getattr(request, "param", "exact")
    ready: Future[None] = Future()
    stop: Future[None] = Future()
    
    async def reply(http_request: web.Request) -> web.Response:
        """Report the file length and reply to a byte-range request."""
        if http_request.method == "HEAD":
            return web.Response(headers={"Content-Length": str(size)})
        if mode == "whole":
            return web.Response(body=content)
        requested = http_request.headers["Range"].removeprefix("bytes=")
        first, last = map(int, requested.split("-"))
        if mode == "shifted":
            first += 1
            last += 1
        return web.Response(
            status=206,
            body=content[first:last + 1],
            headers={"Content-Range": f"bytes {first}-{last}/{size}"},
        )
    
    async def serve(listener: socket.socket) -> None:
        """Run the HTTP server until fixture teardown signals the thread."""
        app = web.Application()
        app.router.add_get("/shell.hdf5", reply)
        runner = web.AppRunner(app)
        await runner.setup()
        try:
            await web.SockSite(runner, listener).start()
            ready.set_result(None)
            await asyncio.wrap_future(stop)
        finally:
            await runner.cleanup()
    
    # Bind in the fixture so a sandbox failure reaches pytest immediately.
    with socket.socket() as listener, ThreadPoolExecutor(max_workers=1) as pool:
        listener.bind(("127.0.0.1", 0))
        address, port = listener.getsockname()
        thread = pool.submit(asyncio.run, serve(listener))
        try:
            ready.result(timeout=10)
            yield f"http://{address}:{port}/shell.hdf5"
        finally:
            stop.set_result(None)
            thread.result(timeout=10)


def test_read_columns_transfers_only_part_of_the_diffsky_file(
    range_shell: Path,
    range_server: str,
) -> None:
    """The range-backed read equals the local table with less payload than the file.

    Arguments
    ---------
    range_shell : pathlib.Path
        Local fabricated shell.
    range_server : str
        Loopback address serving the shell with correct ranges.
    """
    with open_file(range_shell) as file:
        local = read_columns(file, COLUMNS)
    budget = TransferBudget()
    with open_file(range_server, budget=budget) as file:
        remote = read_columns(file, COLUMNS)
    pd.testing.assert_frame_equal(remote, local)
    assert 0 < budget.bytes_received < 0.8 * range_shell.stat().st_size


@pytest.mark.parametrize(
    "range_server, message",
    [("whole", "got HTTP 200"), ("shifted", "Content-Range 'bytes 1-")],
    indirect=["range_server"],
)
def test_read_columns_refuses_an_incorrect_range(
    range_server: str,
    message: str,
) -> None:
    """A byte request fails when the server sends the whole file or a shifted range.

    Arguments
    ---------
    range_server : str
        Loopback address responding to range requests with the chosen fault.
    message : str
        Expected error identifying the invalid reply.
    """
    with pytest.raises(OSError, match=message):
        with open_file(range_server) as file:
            read_columns(file, COLUMNS)

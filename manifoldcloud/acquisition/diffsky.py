"""Read selected columns from local or HTTPS Diffsky HDF5 shells.

A shell is several gigabytes. Over HTTPS, the reader requests only the byte ranges needed to load the requested columns.
"""

import asyncio
from bisect import bisect_right
from collections import OrderedDict
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager
from pathlib import Path
from shutil import copyfile
from typing import Any
from urllib.parse import urlsplit

import aiohttp
import h5py
import hdf5plugin  # noqa: F401  Registers the Blosc2 filter with h5py.
import pandas as pd
from fsspec.asyn import sync
from fsspec.implementations.http import HTTPFile, HTTPFileSystem

GROUPS = ("cores", "synth_cores")
BLOCK_BYTES = 128 * 1024
COALESCE_GAP = 64 * 1024
MAX_RANGE_BYTES = 8 * 1024 * 1024
CONNECTIONS = 4
# The HTTP library supplies its own generic User-Agent.
HEADERS = {"Accept-Encoding": "identity"}
MAX_SUPPORT_BYTES = 64 * 1024 * 1024


class TransferBudget:
    """Cap requested bytes across shells, reserving separately for each retry."""
    
    def __init__(self, limit: int | None = None) -> None:
        """Set the byte limit and initialize transfer counters.

        Arguments
        ---------
        limit : int | None, default None
            Maximum cumulative requested bytes, or None for an unlimited budget.
        """
        self.limit = limit
        self.bytes_reserved = 0
        self.bytes_received = 0
        self.requests = 0
    
    def reserve(self, size: int) -> None:
        """Count one request and its byte range against the transfer limit.

        Arguments
        ---------
        size : int
            Number of payload bytes to reserve before issuing the request.

        Raises
        ------
        ValueError
            If the reservation would exceed the configured budget.
        """
        if self.limit is not None and self.bytes_reserved + size > self.limit:
            raise ValueError(f"Diffsky byte budget exhausted ({self.limit:,} bytes)")
        self.bytes_reserved += size
        self.requests += 1


def _resource(location: Path | str, name: str) -> Path | str:
    """Return the path or URL of one file in a catalogue directory.

    Arguments
    ---------
    location : Path | str
        Local catalogue directory or HTTPS base URL.
    name : str
        Filename within the directory.

    Returns
    -------
    Path | str
        Local file path or absolute HTTPS URL.

    Raises
    ------
    ValueError
        If the remote base URL fails validation.
    """
    location = str(location)
    if "://" not in location:
        return Path(location) / name
    parsed = urlsplit(location)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or any((parsed.username, parsed.password, parsed.query, parsed.fragment))
    ):
        raise ValueError("Diffsky requires a credential-free HTTPS base URL")
    return f"{location.rstrip('/')}/{name}"


def shell_location(location: Path | str, step: int | str) -> Path | str:
    """Return the path or URL of a shell in a catalogue directory.

    Arguments
    ---------
    location : Path | str
        Local catalogue directory or HTTPS base URL.
    step : int | str
        Simulation step number or its integer spelling.

    Returns
    -------
    Path | str
        Local path or HTTPS URL for the shell HDF5 file.
    """
    return _resource(location, f"lc_cores-{int(step)}.diffsky_gals.hdf5")


def curves_location(location: Path | str, catalogue: str) -> Path | str:
    """Return the path or URL of a catalogue's filter transmission curves.

    Arguments
    ---------
    location : Path | str
        Local catalogue directory or HTTPS base URL.
    catalogue : str
        Catalogue label used in the filter curve filename.

    Returns
    -------
    Path | str
        Local path or HTTPS URL for the transmission curve HDF5 file.
    """
    return _resource(location, f"diffsky_{catalogue}_transmission_curves.hdf5")


async def _client(**options: Any) -> aiohttp.ClientSession:
    """Create a bounded HTTP session that leaves response bytes unchanged.

    Arguments
    ---------
    **options : Any
        Additional aiohttp.ClientSession options supplied by fsspec.

    Returns
    -------
    aiohttp.ClientSession
        Session with bounded connections and a 45-second timeout per request.
    """
    return aiohttp.ClientSession(
        connector=aiohttp.TCPConnector(limit=CONNECTIONS),
        timeout=aiohttp.ClientTimeout(total=45),
        auto_decompress=False,
        **options,
    )


@contextmanager
def _filesystem() -> Iterator[tuple[HTTPFileSystem, aiohttp.ClientSession]]:
    """Open an fsspec HTTP filesystem and close its session on exit.

    Yields
    ------
    tuple[HTTPFileSystem, aiohttp.ClientSession]
        Filesystem with a running event loop and the HTTP session attached to it.
    """
    fs = HTTPFileSystem(get_client=_client, skip_instance_cache=True)
    session = sync(fs.loop, fs.set_session)
    try:
        yield fs, session
    finally:
        sync(fs.loop, session.close)


async def _head(session: aiohttp.ClientSession, url: str) -> int:
    """Read the size of a remote Diffsky file using a HEAD request.

    Arguments
    ---------
    session : aiohttp.ClientSession
        HTTP session used for the request.
    url : str
        Absolute HTTPS file URL.

    Returns
    -------
    int
        File length in bytes reported by the server.

    Raises
    ------
    OSError
        If the response lacks a successful status or content length.
    aiohttp.ClientError or TimeoutError
        If an HTTP error or timeout persists through three attempts.
    """
    for attempt in range(3):
        try:
            async with session.head(
                url,
                headers=HEADERS,
                allow_redirects=False,
            ) as response:
                response.raise_for_status()
                if response.status != 200 or "Content-Length" not in response.headers:
                    raise OSError(
                        f"Expected a successful Diffsky HEAD with Content-Length: {url}"
                    )
                return int(response.headers["Content-Length"])
        except (aiohttp.ClientError, TimeoutError):
            if attempt == 2:
                raise
            await asyncio.sleep(2 ** attempt)


def resource_sizes(locations: Iterable[Path | str]) -> list[int]:
    """Return HEAD sizes for HTTPS URLs and filesystem sizes for local paths.

    Arguments
    ---------
    locations : Iterable[Path | str]
        Local paths or absolute HTTPS URLs to check.

    Returns
    -------
    list[int]
        File lengths in bytes in the same order as the locations.
    """
    locations = list(locations)
    if all(isinstance(path, Path) for path in locations):
        return [path.stat().st_size for path in locations]
    with _filesystem() as (fs, session):
        return [
            path.stat().st_size
            if isinstance(path, Path)
            else sync(fs.loop, _head, session, path)
            for path in locations
        ]


async def _download(
    session: aiohttp.ClientSession,
    url: str,
    destination: Path | str,
    size: int,
    budget: TransferBudget,
) -> int:
    """Download a small support file and check its byte length.

    Arguments
    ---------
    session : aiohttp.ClientSession
        HTTP session used for the transfer.
    url : str
        Absolute HTTPS support file URL.
    destination : Path | str
        Local output path opened from the beginning on each attempt.
    size : int
        Expected file length in bytes.
    budget : TransferBudget
        Counter charged for the requested bytes on each attempt and for bytes received.

    Returns
    -------
    int
        Number of bytes written.

    Raises
    ------
    ValueError
        If a request would exceed the transfer budget.
    OSError
        If the response is invalid, exceeds the expected length or cannot be written.
    aiohttp.ClientError or TimeoutError
        If a client error, incomplete response or timeout persists through three attempts.
    """
    for attempt in range(3):
        budget.reserve(size)
        try:
            async with session.get(
                url,
                headers=HEADERS,
                allow_redirects=False,
            ) as response:
                response.raise_for_status()
                if response.status != 200:
                    raise OSError(f"Expected a complete Diffsky support file: {url}")
                received = 0
                with open(destination, "wb") as file:
                    async for block in response.content.iter_chunked(1024 * 1024):
                        received += len(block)
                        budget.bytes_received += len(block)
                        if received > size:
                            raise OSError(
                                "Diffsky returned more payload than the reported size",
                            )
                        file.write(block)
                if received != size:
                    raise aiohttp.ClientPayloadError("Incomplete Diffsky support file")
                return size
        except (aiohttp.ClientError, TimeoutError):
            if attempt == 2:
                raise
            await asyncio.sleep(2 ** attempt)


def _check_support_size(size: int) -> None:
    """Require a support file to fit within the allowed copy size.

    Arguments
    ---------
    size : int
        Support file length in bytes.

    Raises
    ------
    ValueError
        If the file exceeds MAX_SUPPORT_BYTES.
    """
    if size > MAX_SUPPORT_BYTES:
        raise ValueError(f"Refusing to copy {size:,} bytes as a Diffsky support file")


def copy_resource(
    source: Path | str,
    destination: Path | str,
    *,
    budget: TransferBudget | None = None,
) -> int:
    """Copy one small support file from a local folder or over HTTPS.

    Arguments
    ---------
    source : Path | str
        Local file path or HTTPS file URL.
    destination : Path | str
        Local path where the copy is written.
    budget : TransferBudget | None, default None
        Shared counter for a remote transfer, or None to use an unlimited local counter for that transfer.

    Returns
    -------
    int
        Length of the copy in bytes.

    Raises
    ------
    ValueError
        If the file exceeds MAX_SUPPORT_BYTES or a remote request would exceed the transfer budget.
    """
    if isinstance(source, Path):
        size = source.stat().st_size
        _check_support_size(size)
        copyfile(source, destination)
        return size
    budget = TransferBudget() if budget is None else budget
    with _filesystem() as (fs, session):
        size = sync(fs.loop, _head, session, source)
        _check_support_size(size)
        return sync(fs.loop, _download, session, source, destination, size, budget)


def _coalesce(ranges: Iterable[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge nearby byte ranges within the maximum coalesced request size.

    Arguments
    ---------
    ranges : Iterable[tuple[int, int]]
        Byte intervals with an inclusive start and exclusive end.

    Returns
    -------
    list[tuple[int, int]]
        Deduplicated intervals ordered by start offset.
    """
    merged = []
    for start, end in sorted(set(ranges)):
        if (
            merged
            and start <= merged[-1][1] + COALESCE_GAP
            and end <= merged[-1][0] + MAX_RANGE_BYTES
        ):
            left, right = merged[-1]
            merged[-1] = (left, max(right, end))
        else:
            merged.append((start, end))
    return merged


class _RangeFile(HTTPFile):
    """Use fsspec's file interface with strict ranges and bounded prefetch."""
    
    def __init__(
        self,
        fs: HTTPFileSystem,
        url: str,
        session: aiohttp.ClientSession,
        size: int,
        budget: TransferBudget,
    ) -> None:
        """Set up the file interface, prefetched ranges and metadata cache.

        Arguments
        ---------
        fs : HTTPFileSystem
            Filesystem supplying the event loop for range requests.
        url : str
            Absolute HTTPS URL for the shell HDF5 file.
        session : aiohttp.ClientSession
            HTTP session used for range requests.
        size : int
            Size of the shell file in bytes.
        budget : TransferBudget
            Shared counter for requested and received payload bytes.
        """
        self.budget = budget
        self._parts = {}
        self._starts = []
        self._blocks = OrderedDict()
        super().__init__(
            fs,
            url,
            session=session,
            size=size,
            cache_type="none",
            loop=fs.loop,
        )
    
    async def _request(self, start: int, end: int) -> bytes:
        """Fetch one byte range and verify the server sent that exact range.

        Arguments
        ---------
        start : int
            Position in bytes of the first requested byte.
        end : int
            Position in bytes immediately after the requested range.

        Returns
        -------
        bytes
            Payload for the requested interval, with length end minus start.

        Raises
        ------
        OSError
            If the request covers the whole file or the response headers or payload length do not match the requested range.
        ValueError
            If a request would exceed the transfer budget.
        aiohttp.ClientError or TimeoutError
            If a client error, short response or timeout persists through three attempts.
        """
        if start == 0 and end == self.size:
            raise OSError("Refusing a whole-file download for a Diffsky shell")
        expected = end - start
        headers = {**HEADERS, "Range": f"bytes={start}-{end - 1}"}
        for attempt in range(3):
            self.budget.reserve(expected)
            try:
                async with self.session.get(
                    self.url,
                    headers=headers,
                    allow_redirects=False,
                ) as response:
                    response.raise_for_status()
                    content_range = response.headers.get("Content-Range")
                    requested_range = f"bytes {start}-{end - 1}/"
                    if (
                        response.status != 206
                        or content_range not in (
                            f"{requested_range}{self.size}",
                            f"{requested_range}*",
                        )
                        or response.content_length not in (None, expected)
                    ):
                        raise OSError(
                            f"Expected Diffsky range {start}-{end - 1}/{self.size}; got HTTP "
                            f"{response.status}, Content-Range {content_range!r}, "
                            f"Content-Length {response.content_length!r}"
                        )
                    
                    # Check the accumulated payload length as the chunks arrive.
                    value = bytearray()
                    async for block in response.content.iter_chunked(1024 * 1024):
                        self.budget.bytes_received += len(block)
                        value.extend(block)
                        if len(value) > expected:
                            raise OSError(
                                "Diffsky returned more payload than the requested range"
                            )
                    if len(value) != expected:
                        raise aiohttp.ClientPayloadError("Incomplete Diffsky range")
                    return bytes(value)
            except (aiohttp.ClientError, TimeoutError):
                if attempt == 2:
                    raise
                await asyncio.sleep(2 ** attempt)
    
    def _remember_block(self, start: int, data: bytes) -> None:
        """Cache a block and evict the least recently used one if the cache is full.

        Arguments
        ---------
        start : int
            Position of the first byte of the block in the shell file.
        data : bytes
            Bytes of the retrieved block.
        """
        self._blocks[start] = data
        self._blocks.move_to_end(start)
        if len(self._blocks) > 256:
            self._blocks.popitem(last=False)
    
    def _block(self, start: int) -> bytes:
        """Return a metadata block, requesting it only on a cache miss.

        Arguments
        ---------
        start : int
            Position of the first byte of the block in the shell file.

        Returns
        -------
        bytes
            Up to BLOCK_BYTES bytes beginning at start and ending at or before EOF.
        """
        if start not in self._blocks:
            data = sync(
                self.loop,
                self._request,
                start,
                min(start + BLOCK_BYTES, self.size),
            )
            self._remember_block(start, data)
        self._blocks.move_to_end(start)
        return self._blocks[start]
    
    def _fetch_range(self, start: int, end: int) -> bytes:
        """Read an interval from prefetched bytes, cached blocks or HTTPS.

        Arguments
        ---------
        start : int
            Position in bytes of the first requested byte.
        end : int
            Position in bytes immediately after the requested interval, clipped at EOF.

        Returns
        -------
        bytes
            Bytes within the requested interval, or empty bytes for an empty interval.
        """
        end = min(end, self.size)
        if start >= end:
            return b""
        
        # Reuse an already prefetched interval if it covers this entire read.
        idx = bisect_right(self._starts, start) - 1
        if idx >= 0:
            left = self._starts[idx]
            data = self._parts[left]
            if end <= left + len(data):
                return data[start - left:end - left]
        
        # Fetch large reads directly and serve small reads from cached blocks.
        if end - start >= BLOCK_BYTES:
            return sync(self.loop, self._request, start, end)
        first = start // BLOCK_BYTES * BLOCK_BYTES
        parts = [
            self._block(left)[max(0, start - left):end - left]
            for left in range(first, end, BLOCK_BYTES)
        ]
        return b"".join(parts)
    
    async def _load_ranges(self, ranges: Iterable[tuple[int, int]]) -> dict[int, bytes]:
        """Fetch byte ranges concurrently and return them by start offset.

        Arguments
        ---------
        ranges : Iterable[tuple[int, int]]
            Byte intervals with an inclusive start and exclusive end.

        Returns
        -------
        dict[int, bytes]
            Interval start offsets mapped to their payload bytes.

        Raises
        ------
        Exception
            First failure reported by a worker while fetching a range.
        """
        remaining = iter(ranges)
        results = {}
        failures = []
        
        async def worker() -> None:
            """Fetch ranges from the shared iterator until it is exhausted or a worker fails."""
            for start, end in remaining:
                if failures:
                    break
                try:
                    results[start] = await self._request(start, end)
                except Exception as error:
                    failures.append(error)
        
        await asyncio.gather(*(worker() for _ in range(CONNECTIONS)))
        if failures:
            raise failures[0]
        return results
    
    def prefetch_headers(
        self,
        groups: Iterable[h5py.Group],
        columns: Sequence[str],
    ) -> None:
        """Batch metadata reads by using the HDF5 addresses of hard links.

        Arguments
        ---------
        groups : Iterable[h5py.Group]
            HDF5 data groups to inspect for column links.
        columns : Sequence[str]
            Column names to look up in each group.

        Raises
        ------
        KeyError
            If a group has no link for a requested column.
        """
        addresses = set()
        for group in groups:
            for column in columns:
                try:
                    link = group.id.links.get_info(column.encode())
                except (KeyError, RuntimeError) as error:
                    raise KeyError(
                        f"Missing Diffsky column {column!r} in {group.name}",
                    ) from error
                if link.type == h5py.h5l.TYPE_HARD:
                    addresses.add(link.u // BLOCK_BYTES * BLOCK_BYTES)
        
        # Fetch uncached metadata blocks together and save them individually.
        ranges = [
            (start, min(start + BLOCK_BYTES, self.size))
            for start in addresses if start not in self._blocks
        ]
        for start, data in sync(
            self.loop,
            self._load_ranges,
            _coalesce(ranges),
        ).items():
            for offset in range(0, len(data), BLOCK_BYTES):
                self._remember_block(start + offset, data[offset:offset + BLOCK_BYTES])
    
    @contextmanager
    def prefetch(self, datasets: Iterable[h5py.Dataset]) -> Iterator[None]:
        """Make the chosen dataset byte ranges available until the context exits.

        Arguments
        ---------
        datasets : Iterable[h5py.Dataset]
            HDF5 datasets whose allocated chunks or contiguous bytes should be fetched.

        Yields
        ------
        None
            Context in which the range-backed file can reuse the prefetched bytes.
        """
        ranges = []
        for dataset in datasets:
            if dataset.chunks:
                for index in range(dataset.id.get_num_chunks()):
                    chunk = dataset.id.get_chunk_info(index)
                    ranges.append((chunk.byte_offset, chunk.byte_offset + chunk.size))
            elif dataset.size and dataset.id.get_offset() is not None:
                offset = dataset.id.get_offset()
                ranges.append((offset, offset + dataset.nbytes))
        
        # Keep the byte ranges only for the duration of this read.
        try:
            self._parts = sync(self.loop, self._load_ranges, _coalesce(ranges))
            self._starts = sorted(self._parts)
            yield
        finally:
            self._parts.clear()
            self._starts.clear()


@contextmanager
def open_shell(
    location: Path | str,
    step: int | str,
    *,
    budget: TransferBudget | None = None,
) -> Iterator[h5py.File]:
    """Open one shell, using only bounded HTTP byte ranges for a remote file.

    Arguments
    ---------
    location : Path | str
        Local catalogue directory or HTTPS base URL.
    step : int | str
        Simulation step number or its integer spelling.
    budget : TransferBudget | None, default None
        Shared counter for remote range requests, or None to use an unlimited counter for this shell.

    Yields
    ------
    h5py.File
        Read-only shell file handle, valid until the surrounding context exits.
    """
    path = shell_location(location, step)
    if isinstance(path, Path):
        with h5py.File(path, "r") as handle:
            handle._catalogue_folder = path.parent.name
            yield handle
        return
    
    # Keep the remote session, range-backed file and HDF5 handle open together.
    budget = TransferBudget() if budget is None else budget
    with _filesystem() as (fs, session):
        size = sync(fs.loop, _head, session, path)
        with (
            _RangeFile(fs, path, session, size, budget) as remote,
            h5py.File(remote, "r") as handle,
        ):
            handle._catalogue_folder = Path(urlsplit(path).path).parent.name
            handle._range_file = remote
            yield handle


def read_columns(file: h5py.File, columns: Iterable[str]) -> pd.DataFrame:
    """Return the requested columns, with simulated rows before synthetic rows.

    Arguments
    ---------
    file : h5py.File
        Open shell file containing the simulated and synthetic data groups.
    columns : Iterable[str]
        Dataset names in the desired order. The is_synthetic flag is added by this function.

    Returns
    -------
    pd.DataFrame
        Table of shape (rows, len(columns) + 1), with one row per galaxy, the requested columns in input order and a final is_synthetic column.

    Raises
    ------
    ValueError
        If names occur more than once or include is_synthetic.
    KeyError
        If a requested group or dataset is missing.
    """
    columns = list(columns)
    if len(set(columns)) != len(columns) or "is_synthetic" in columns:
        raise ValueError(
            "Requested Diffsky columns must be unique and exclude is_synthetic",
        )
    
    # Locate the groups and identify the datasets before reading their values.
    groups = [file[f"{name}/data"] for name in GROUPS]
    remote = getattr(file, "_range_file", None)
    if remote is not None:
        remote.prefetch_headers(groups, columns)
    datasets = []
    for group in groups:
        try:
            datasets.append([group[column] for column in columns])
        except KeyError as error:
            missing = next(column for column in columns if column not in group)
            raise KeyError(
                f"Missing Diffsky column {missing!r} in {group.name}",
            ) from error
    row_counts = [
        len(items[0] if items else next(iter(group.values())))
        for items, group in zip(datasets, groups, strict=True)
    ]
    
    def frames() -> list[pd.DataFrame]:
        """Read each group into a table carrying its synthetic-row flag."""
        return [
            pd.DataFrame(
                {
                    **{column: dataset[:] for column, dataset in zip(columns, group)},
                    "is_synthetic": synthetic,
                },
                index=range(count),
            )
            for group, count, synthetic in zip(datasets, row_counts, (False, True))
        ]
    
    # Read the columns from local datasets or from prefetched remote ranges.
    if remote is None:
        parts = frames()
    else:
        with remote.prefetch(dataset for group in datasets for dataset in group):
            parts = frames()
    return pd.concat(parts, ignore_index=True)


def shell_info(file: h5py.File) -> dict[str, str | tuple[float, ...] | dict[str, int]]:
    """Return the redshift bounds, row and column counts, and catalogue label.

    Arguments
    ---------
    file : h5py.File
        Open shell file containing the header and both data groups.

    Returns
    -------
    dict[str, str | tuple[float, ...] | dict[str, int]]
        Catalogue label, dimensionless shell redshift bounds and counts per data group.
    """
    header = file["header"]
    groups = {name: file[f"{name}/data"] for name in GROUPS}
    catalogue = header.attrs.get("catalogue", header.attrs.get("catalog_name"))
    if catalogue is None:
        catalogue = getattr(file, "_catalogue_folder", "")
    if isinstance(catalogue, bytes):
        catalogue = catalogue.decode()
    return {
        "catalogue": str(catalogue),
        "z_range": tuple(
            float(value) for value in header["lightcone"].attrs["z_range"]
        ),
        "rows": {
            name: len(
                group["gal_id"] if "gal_id" in group else next(iter(group.values()))
            )
            for name, group in groups.items()
        },
        "columns": {name: len(group) for name, group in groups.items()},
    }

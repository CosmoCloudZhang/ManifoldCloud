"""Query CosmoHub catalogues with in-memory authentication.

The client signs in, submits and polls SQL queries, then streams results to local files. API failures are reported without including request credentials or response bodies.
"""

from pathlib import Path
from time import monotonic, sleep
from typing import Any, Self
from urllib.parse import urljoin, urlsplit

import requests

from manifoldcloud.core.provenance import atomic_path

API_ORIGIN = "https://api.cosmohub.pic.es"
API_HOST = "api.cosmohub.pic.es"
REDIRECTS = {301, 302, 303, 307, 308}
TIMEOUT = (15, 120)


class CosmoHubError(RuntimeError):
    """An API or transport failure with no response body or request details."""
    
    def __init__(self, message: str, status_code: int | None = None) -> None:
        """Store the safe message and its optional HTTP status.

        Arguments
        ---------
        message : str
            Failure description suitable for display.
        status_code : int | None, default None
            HTTP status to append to the message, or None when no status is available.
        """
        self.status_code = status_code
        suffix = f" (HTTP {status_code})" if status_code is not None else ""
        super().__init__(f"{message}{suffix}")


def _origin(url: str | None) -> tuple[str, int]:
    """Return the host and port of an eligible HTTPS URL.

    Arguments
    ---------
    url : str | None
        Absolute result URL to validate. None represents a missing URL and fails validation.

    Returns
    -------
    tuple[str, int]
        Hostname and explicit port, with 443 used by default.

    Raises
    ------
    CosmoHubError
        If the URL is missing, malformed, uses another scheme or contains credentials or a fragment.
    """
    try:
        parsed = urlsplit(url)
        if (
            parsed.scheme == "https"
            and parsed.hostname
            and parsed.username is None
            and parsed.password is None
            and not parsed.fragment
        ):
            port = parsed.port
            return parsed.hostname, 443 if port is None else port
    except (TypeError, ValueError):
        pass
    raise CosmoHubError("CosmoHub supplied an invalid HTTPS result URL")


def _join_url(base: str, location: str) -> str:
    """Resolve a result or redirect location relative to its base URL.

    Arguments
    ---------
    base : str
        Current URL used to resolve a relative location.
    location : str
        Absolute or relative URL supplied by the service.

    Returns
    -------
    str
        Resolved URL.

    Raises
    ------
    CosmoHubError
        If URL resolution fails.
    """
    try:
        return urljoin(base, location)
    except (TypeError, ValueError):
        pass
    raise CosmoHubError("CosmoHub supplied an invalid HTTPS result URL")


def _require_success(response: requests.Response, operation: str) -> None:
    """Require a status in the HTTP 2xx range.

    Arguments
    ---------
    response : requests.Response
        HTTP response to check.
    operation : str
        Operation name for the failure message.

    Raises
    ------
    CosmoHubError
        If the status is outside the success range.
    """
    if not 200 <= response.status_code < 300:
        raise CosmoHubError(f"CosmoHub {operation} failed", response.status_code)


def _json(response: requests.Response, operation: str) -> Any:
    """Decode the response body as JSON.

    Arguments
    ---------
    response : requests.Response
        HTTP response carrying JSON.
    operation : str
        Operation name for the failure message.

    Returns
    -------
    Any
        Decoded JSON value, with its shape determined by the API endpoint.

    Raises
    ------
    CosmoHubError
        If the response cannot be decoded as JSON.
    """
    try:
        return response.json()
    except ValueError:
        pass
    raise CosmoHubError(
        f"CosmoHub {operation} returned invalid JSON",
        response.status_code,
    )


def _query_id(value: object) -> int:
    """Normalize an integer or ASCII decimal string to a query identifier.

    Arguments
    ---------
    value : object
        Unvalidated identifier supplied by a caller or API response.

    Returns
    -------
    int
        Non-negative query identifier.

    Raises
    ------
    CosmoHubError
        If the identifier is invalid.
    """
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    if isinstance(value, str) and value.isascii() and value.isdecimal():
        try:
            return int(value)
        except ValueError:
            pass
    raise CosmoHubError("CosmoHub query ID must be a non-negative integer")


class CosmoHubClient:
    """Talk to the fixed API origin and use its token only on that origin."""
    
    def __init__(self, session: requests.Session | None = None) -> None:
        """Start a session with no token and disable ambient authentication.

        Arguments
        ---------
        session : requests.Session | None, default None
            Session to use and close, or None to create one.
        """
        self._session = requests.Session() if session is None else session
        # Disable the netrc lookup that requests normally performs on redirects.
        self._session.trust_env = False
        self._token = None
    
    def __enter__(self) -> Self:
        """Return the client for use within a context."""
        return self
    
    def __exit__(self, *_exc: object) -> None:
        """Close the session when the context ends.

        Arguments
        ---------
        *_exc : object
            Exception type, value and traceback supplied by the context manager, or three None values on a normal exit.
        """
        self.close()
    
    def close(self) -> None:
        """Discard the token and release HTTP connections."""
        self._token = None
        self._session.close()
    
    def _send(
        self,
        method: str,
        url: str,
        *,
        operation: str,
        headers: dict[str, str] | None = None,
        stream: bool = False,
        **kwargs: Any,
    ) -> requests.Response:
        """Send one request with explicit credentials and verify its origin.

        Arguments
        ---------
        method : str
            HTTP method.
        url : str
            Absolute HTTPS destination.
        operation : str
            Operation name for the failure message.
        headers : dict[str, str] | None, default None
            Headers to supply explicitly, or None to provide no custom headers.
        stream : bool, default False
            Whether the caller will stream the response body.
        **kwargs : Any
            Additional requests.Request options, whose value types vary by option.

        Returns
        -------
        requests.Response
            HTTP response, including redirect responses for the caller to handle.

        Raises
        ------
        CosmoHubError
            If request preparation or transmission fails or the origin changes.
        """
        try:
            # Start with only explicit headers, without session cookies or auth.
            request = requests.Request(method, url, headers=headers, **kwargs).prepare()
            if _origin(request.url) != _origin(url):
                raise CosmoHubError(
                    "CosmoHub result URL changed origin during preparation",
                )
            return self._session.send(
                request,
                allow_redirects=False,
                timeout=TIMEOUT,
                stream=stream,
                proxies={},
                verify=True,
                cert=None,
            )
        except (requests.RequestException, ValueError):
            pass
        raise CosmoHubError(f"CosmoHub {operation} request failed")
    
    def _rotate_token(self, response: requests.Response) -> None:
        """Replace the in-memory token when the service sends a valid new one.

        Arguments
        ---------
        response : requests.Response
            Response from the API origin, whose X-Token header may be absent.

        Raises
        ------
        CosmoHubError
            If a token header contains whitespace or non-printable ASCII characters.
        """
        token = response.headers.get("X-Token")
        if token:
            if token.strip() != token or any(
                ord(character) < 33 or ord(character) > 126 for character in token
            ):
                raise CosmoHubError(
                    "CosmoHub returned an invalid token header",
                    response.status_code,
                )
            self._token = token
    
    def _authenticated_headers(self) -> dict[str, str]:
        """Build the authorization header from the in-memory token.

        Returns
        -------
        dict[str, str]
            Request headers containing token authorization.

        Raises
        ------
        CosmoHubError
            If the client has no token.
        """
        if not self._token:
            raise CosmoHubError("CosmoHub sign-in is required")
        return {"Authorization": f"Token {self._token}"}
    
    def sign_in(self, email: str, password: str) -> None:
        """Exchange HTTP Basic credentials once for an in-memory session token.

        Arguments
        ---------
        email : str
            Email address of the CosmoHub account.
        password : str
            Password of the CosmoHub account.

        Raises
        ------
        CosmoHubError
            If sign-in fails or returns no valid session token.
        """
        self._token = None
        with self._send(
            "GET",
            f"{API_ORIGIN}/user",
            operation="sign-in",
            auth=(email, password),
        ) as response:
            try:
                _require_success(response, "sign-in")
                self._rotate_token(response)
                if self._token is None:
                    raise CosmoHubError(
                        "CosmoHub sign-in returned no session token",
                        response.status_code,
                    )
            finally:
                # Clear the Basic credentials from the completed request.
                if response.request is not None:
                    response.request.headers.pop("Authorization", None)
    
    def _api(self, method: str, path: str, operation: str, **kwargs: Any) -> Any:
        """Send an authenticated request to the fixed API origin.

        Arguments
        ---------
        method : str
            HTTP method.
        path : str
            API endpoint path beginning with a slash.
        operation : str
            Operation name for the failure message.
        **kwargs : Any
            Additional requests.Request options forwarded to the request sender.

        Returns
        -------
        Any
            Decoded JSON of any shape, or None when the server indicates HTTP 204 or replies with JSON null.

        Raises
        ------
        CosmoHubError
            If authentication, transmission, the response status or JSON decoding fails.
        """
        with self._send(
            method,
            f"{API_ORIGIN}{path}",
            operation=operation,
            headers=self._authenticated_headers(),
            **kwargs,
        ) as response:
            self._rotate_token(response)
            _require_success(response, operation)
            if response.status_code != 204:
                return _json(response, operation)
        return None
    
    def catalog_metadata(self, catalogue_id: int | str) -> Any:
        """Return the API metadata for a catalogue.

        Arguments
        ---------
        catalogue_id : int | str
            Non-negative catalogue identifier or its decimal spelling.

        Returns
        -------
        Any
            Metadata value decoded from the service's JSON response, or None when no content is returned.

        Raises
        ------
        CosmoHubError
            If the identifier is invalid or the metadata request fails.
        """
        identifier = _query_id(catalogue_id)
        return self._api("GET", f"/catalogs/{identifier}", "catalogue metadata")
    
    def check_syntax(self, sql: str) -> Any:
        """Check SQL syntax and return the service response.

        Arguments
        ---------
        sql : str
            Query text to check.

        Returns
        -------
        Any
            JSON value returned by the syntax endpoint, or None when no content is returned.

        Raises
        ------
        CosmoHubError
            If the service rejects the syntax or the API request fails.
        """
        result = self._api(
            "GET",
            "/catalogs/syntax",
            "syntax check",
            params={"sql": sql},
        )
        if result is False or (
            isinstance(result, dict)
            and (
                result.get("valid") is False
                or result.get("success") is False
                or result.get("error")
            )
        ):
            raise CosmoHubError("CosmoHub rejected the query syntax")
        return result
    
    def submit(self, sql: str) -> int:
        """Submit SQL as a Parquet query and return its identifier.

        Arguments
        ---------
        sql : str
            Query text to execute.

        Returns
        -------
        int
            Identifier to use when polling for the result.

        Raises
        ------
        CosmoHubError
            If submission fails or the API returns no valid query identifier.
        """
        result = self._api(
            "POST",
            "/queries",
            "query submission",
            json={"sql": sql, "format": "parquet"},
        )
        if not isinstance(result, dict) or "id" not in result:
            raise CosmoHubError("CosmoHub query submission returned no query ID")
        return _query_id(result["id"])
    
    def poll(
        self,
        query_id: int | str,
        *,
        interval: float = 10,
        timeout: float = 7200,
    ) -> str:
        """Poll CosmoHub for the completed result's download URL.

        Arguments
        ---------
        query_id : int | str
            Non-negative query identifier or its decimal spelling.
        interval : float, default 10
            Maximum delay in seconds between status requests.
        timeout : float, default 7200
            Polling window in seconds, checked after each non-terminal status response.

        Returns
        -------
        str
            Result URL supplied by CosmoHub.

        Raises
        ------
        ValueError
            If the interval or timeout is negative.
        CosmoHubError
            If the identifier, API response or status is invalid, the query fails or is cancelled, or polling times out.
        """
        identifier = _query_id(query_id)
        if interval < 0 or timeout < 0:
            raise ValueError("Polling interval and timeout must be non-negative")
        deadline = monotonic() + timeout
        while True:
            result = self._api("GET", "/queries", "query status")
            # Accept the website's plain list of queries and the object with a "queries" key.
            queries = result.get("queries") if isinstance(result, dict) else result
            if not isinstance(queries, list):
                raise CosmoHubError("CosmoHub returned an invalid query list")
            for entry in queries:
                if isinstance(entry, dict) and str(entry.get("id")) == str(identifier):
                    status = entry.get("status")
                    if status == "SUCCEEDED":
                        url = entry.get("download_results")
                        if not isinstance(url, str) or not url:
                            raise CosmoHubError(
                                "CosmoHub query succeeded without a result URL",
                            )
                        return url
                    if status == "FAILED":
                        raise CosmoHubError("CosmoHub query FAILED")
                    if status == "CANCELLED":
                        raise CosmoHubError("CosmoHub query CANCELLED")
                    if status not in ("PENDING", "PROCESSING"):
                        raise CosmoHubError("CosmoHub returned an unknown query status")
                    break
            
            # Limit the wait before the next status request to the time remaining.
            remaining = deadline - monotonic()
            if remaining <= 0:
                raise CosmoHubError("CosmoHub query polling timed out")
            sleep(min(interval, remaining))
    
    def download(self, url: str, output: Path | str) -> Path:
        """Stream a query result to disk, sending the token only to the API origin.

        Arguments
        ---------
        url : str
            HTTPS result URL or a path relative to the API origin.
        output : Path | str
            Destination path, published after the complete body has been written.

        Returns
        -------
        Path
            Path of the stored result.

        Raises
        ------
        CosmoHubError
            If a URL, redirect or HTTP response is invalid, or the transfer is interrupted.
        OSError
            If the local result cannot be written.
        """
        output = Path(output)
        url = _join_url(f"{API_ORIGIN}/", url)
        may_send_token = True
        for hop in range(6):
            # Validate every hop even after credentials have been dropped.
            origin = _origin(url)
            may_send_token = may_send_token and origin == (API_HOST, 443)
            headers = self._authenticated_headers() if may_send_token else None
            with self._send(
                "GET",
                url,
                operation="result download",
                headers=headers,
                stream=True,
            ) as response:
                if may_send_token:
                    self._rotate_token(response)
                if response.status_code in REDIRECTS:
                    location = response.headers.get("Location")
                    if not location or hop == 5:
                        raise CosmoHubError(
                            "CosmoHub result redirect failed",
                            response.status_code,
                        )
                    url = _join_url(url, location)
                    continue
                
                # Publish the file only after the response body has been read.
                _require_success(response, "result download")
                try:
                    with atomic_path(output) as part, part.open("wb") as target:
                        for chunk in response.iter_content(chunk_size=1024 * 1024):
                            target.write(chunk)
                    return output
                except requests.RequestException:
                    pass
                raise CosmoHubError(
                    "CosmoHub result download was interrupted",
                    response.status_code,
                )
        raise CosmoHubError("CosmoHub result redirect limit exceeded")

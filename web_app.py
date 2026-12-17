"""Serve a local web dashboard for the Football Match Monitor.

Run with ``python web_app.py`` from any directory. The server uses only the
Python standard library in addition to the monitor's existing requests dependency.
"""

import json
import logging
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor, as_completed
from collections import deque
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from threading import RLock
from typing import cast
from urllib.parse import SplitResult, parse_qs, urlsplit
from uuid import uuid4

import football_monitor as monitor

PROJECT_ROOT = Path(__file__).resolve().parent
WEB_ROOT = PROJECT_ROOT / "web"
CONFIG_PATH = PROJECT_ROOT / "config.json"
TEST_RESULTS_DIR = PROJECT_ROOT / "test_files"
LOGGER = logging.getLogger("football_monitor.web")
MAX_REQUEST_BYTES = 16_384
MAX_LOG_LINES = 100
STARTUP_TEST_TIMEOUT_SECONDS = 300
ESPN_LEAGUE_INDEX_URL = (
    "https://sports.core.api.espn.com/v2/sports/soccer/leagues?limit=1000"
)
UK_LEAGUE_CODE_PREFIXES = ("eng.", "sco.")
ESPN_TEAMS_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/teams?limit=1000"
)
CONFIG_FIELDS = {
    "league",
    "team_filter",
    "output_file",
    "status_filter",
    "log_file",
    "timeout_seconds",
}
STATIC_FILES = {
    "/": ("index.html", "text/html; charset=utf-8"),
    "/styles.css": ("styles.css", "text/css; charset=utf-8"),
    "/app.js": ("app.js", "text/javascript; charset=utf-8"),
}


def _validate_web_filenames(config_data: dict) -> None:
    """Restrict dashboard-managed output files to the project root.

    Args:
        config_data: Validated runtime settings.

    Returns:
        None.

    Raises:
        ValueError: If a report or log setting is not a plain filename.
    """
    for key in ("output_file", "log_file"):
        filename = config_data[key]
        if (
            not filename
            or filename in {".", ".."}
            or any(character in filename for character in '<>:"/\\|?*')
            or any(ord(character) < 32 for character in filename)
            or not filename.isascii()
        ):
            raise ValueError(f"{key} must be a filename in the project folder, not a path.")


def run_startup_tests() -> int:
    """Run pytest and save a unique, complete report for this application launch.

    Args:
        None.

    Returns:
        Pytest's exit code, or 1 if tests cannot run or the report cannot be saved.

    Raises:
        None.
    """
    timestamp = datetime.now().astimezone().strftime("%Y%m%d_%H%M%S_%f")
    report_path = TEST_RESULTS_DIR / f"test_results_{timestamp}_{uuid4().hex[:8]}.txt"
    command = [sys.executable, "-m", "pytest", "-v", "--tb=short"]

    try:
        process_result = subprocess.run(
            command,
            cwd=PROJECT_ROOT,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=STARTUP_TEST_TIMEOUT_SECONDS,
            check=False,
        )
        test_exit_code = process_result.returncode
        standard_output = process_result.stdout
        error_output = process_result.stderr
    except subprocess.TimeoutExpired as error:
        test_exit_code = 1
        standard_output = ""
        error_output = (
            f"Pytest exceeded the {STARTUP_TEST_TIMEOUT_SECONDS}-second startup limit. "
            f"{error}"
        )
    except OSError as error:
        test_exit_code = 1
        standard_output = ""
        error_output = f"Pytest could not be started: {error}"

    report = "\n".join(
        [
            "Football Match Monitor - Startup Test Results",
            f"Started: {datetime.now().astimezone().isoformat(timespec='seconds')}",
            f"Command: {' '.join(command)}",
            f"Exit code: {test_exit_code}",
            "",
            "=== Test output ===",
            standard_output.rstrip() or "(No standard output.)",
            "",
            "=== Error output ===",
            error_output.rstrip() or "(No error output.)",
            "",
        ]
    )

    try:
        TEST_RESULTS_DIR.mkdir(parents=True, exist_ok=True)
        report_path.write_text(report, encoding="utf-8")
    except OSError as error:
        LOGGER.error("Could not write startup test report '%s': %s", report_path, error)
        sys.stderr.write(
            f"Could not save the test results to '{report_path}'. "
            "Check folder permissions; the dashboard was not started.\n"
        )
        return 1

    if test_exit_code:
        LOGGER.error(
            "Startup test suite failed with exit code %s. Results: %s",
            test_exit_code,
            report_path,
        )
        sys.stderr.write(
            f"Startup tests failed with exit code {test_exit_code}; "
            f"the dashboard was not started. Results: {report_path}\n"
        )
        return test_exit_code

    LOGGER.info("Startup tests passed. Full results: %s", report_path)
    sys.stdout.write(f"Startup tests passed. Full results: {report_path}\n")
    return 0


def _request_espn_json(url: str, timeout_seconds: int | float) -> dict:
    """Fetch and validate a JSON object from an ESPN discovery endpoint.

    Args:
        url: Fixed ESPN endpoint URL.
        timeout_seconds: HTTP request timeout from validated configuration.

    Returns:
        Decoded JSON object returned by ESPN.

    Raises:
        requests.exceptions.RequestException: If the request fails.
        ValueError: If ESPN returns a non-object JSON value.
    """
    response = monitor.requests.get(url, timeout=timeout_seconds)
    if response.status_code != 200:
        raise monitor.requests.exceptions.HTTPError(
            f"Unexpected HTTP status code: {response.status_code}",
            response=response,
        )

    payload = response.json()
    if not isinstance(payload, dict):
        raise ValueError("ESPN returned a JSON value that is not an object.")
    return payload


def _parse_league_catalog(payload: dict) -> list[dict]:
    """Extract unique UK league codes from the ESPN soccer Core API index.

    Args:
        payload: Decoded response from ESPN's soccer league index.

    Returns:
        Sorted entries containing each available league code.

    Raises:
        ValueError: If the response does not contain a valid league reference list.
    """
    items = payload.get("items")
    if not isinstance(items, list):
        raise ValueError('The ESPN league index did not contain an "items" list.')

    league_codes = set()
    reference_prefix = "/v2/sports/soccer/leagues/"
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("$ref"), str):
            continue
        reference = urlsplit(item["$ref"])
        if reference.netloc.lower() != "sports.core.api.espn.com":
            continue
        if not reference.path.startswith(reference_prefix):
            continue
        league_code = reference.path[len(reference_prefix):]
        if league_code and all(
            character.isalnum() or character in "._-" for character in league_code
        ) and league_code.startswith(UK_LEAGUE_CODE_PREFIXES):
            league_codes.add(league_code)

    if not league_codes:
        raise ValueError("The ESPN league index did not contain any UK league codes.")
    return [{"code": league_code} for league_code in sorted(league_codes)]


def _parse_team_catalog(payload: dict, league_code: str) -> dict:
    """Extract active team names and league details from ESPN's teams response.

    Args:
        payload: Decoded response from the ESPN per-league teams endpoint.
        league_code: ESPN league code used to request the response.

    Returns:
        League code, display name, and its available team names.

    Raises:
        ValueError: If ESPN's response does not contain the expected league data.
    """
    sports = payload.get("sports")
    if not isinstance(sports, list) or not sports or not isinstance(sports[0], dict):
        raise ValueError('The ESPN teams response did not contain a "sports" list.')

    leagues = sports[0].get("leagues")
    if not isinstance(leagues, list) or not leagues or not isinstance(leagues[0], dict):
        raise ValueError('The ESPN teams response did not contain a "leagues" list.')

    league_data = leagues[0]
    league_name = league_data.get("name")
    team_entries = league_data.get("teams")
    if not isinstance(league_name, str) or not isinstance(team_entries, list):
        raise ValueError("The ESPN teams response is missing league names or teams.")

    team_names = set()
    for entry in team_entries:
        team_data = entry.get("team") if isinstance(entry, dict) else None
        if not isinstance(team_data, dict) or team_data.get("isActive") is False:
            continue
        display_name = team_data.get("displayName")
        if isinstance(display_name, str) and display_name:
            team_names.add(display_name)

    if not team_names:
        raise ValueError(f"ESPN did not list any active teams for league '{league_code}'.")

    return {
        "code": league_code,
        "name": league_name,
        "teams": sorted(team_names, key=str.casefold),
    }


def _fetch_team_catalog(league_code: str, timeout_seconds: int | float) -> dict:
    """Fetch one league's team list and ensure ESPN has active teams for it.

    Args:
        league_code: ESPN league code to verify.
        timeout_seconds: HTTP request timeout from validated configuration.

    Returns:
        League metadata and its active teams.

    Raises:
        requests.exceptions.RequestException: If ESPN cannot serve the teams endpoint.
        ValueError: If ESPN returns malformed data or no active teams.
    """
    teams_url = ESPN_TEAMS_URL.format(league=league_code)
    payload = _request_espn_json(teams_url, timeout_seconds)
    return _parse_team_catalog(payload, league_code)


def _load_uk_league_catalog(
    payload: dict,
    timeout_seconds: int | float,
) -> tuple[list[dict], dict[str, dict]]:
    """Keep only UK league entries whose ESPN teams endpoint lists teams.

    Args:
        payload: Decoded response from ESPN's soccer league index.
        timeout_seconds: HTTP request timeout from validated configuration.

    Returns:
        Display-ready league options and cached team data keyed by league code.

    Raises:
        ValueError: If the ESPN index is invalid or no listed UK league has teams.
    """
    league_candidates = _parse_league_catalog(payload)
    team_catalogs = {}
    with ThreadPoolExecutor(max_workers=4) as executor:
        pending_requests = {
            executor.submit(
                _fetch_team_catalog,
                league["code"],
                timeout_seconds,
            ): league["code"]
            for league in league_candidates
        }
        for request in as_completed(pending_requests):
            league_code = pending_requests[request]
            try:
                team_catalogs[league_code] = request.result()
            except (monitor.requests.exceptions.RequestException, ValueError) as error:
                LOGGER.warning(
                    "Excluding ESPN league '%s' because its teams could not be verified: %s",
                    league_code,
                    error,
                )

    if not team_catalogs:
        raise ValueError("ESPN did not provide teams for any available UK league.")

    league_catalog = [
        {"code": league_code, "name": team_data["name"]}
        for league_code, team_data in team_catalogs.items()
    ]
    league_catalog.sort(key=lambda league: (league["name"].casefold(), league["code"]))
    return league_catalog, team_catalogs


class DashboardServer(ThreadingHTTPServer):
    """HTTP server that holds the validated configuration and latest run."""

    def __init__(self, address: tuple[str, int], handler: type[BaseHTTPRequestHandler],
                 config_data: dict) -> None:
        """Create a dashboard server bound to the configured local address.

        Args:
            address: Host and port tuple for the server.
            handler: Request handler class.
            config_data: Validated application configuration.

        Returns:
            None.

        Raises:
            OSError: If the server cannot bind to the requested address.
        """
        self.config_data = config_data
        self.last_run_result: dict | None = None
        self.league_catalog: list[dict] | None = None
        self.team_catalogs: dict[str, dict] = {}
        self.state_lock = RLock()
        super().__init__(address, handler)


class DashboardHandler(BaseHTTPRequestHandler):
    """Handle static dashboard assets and same-origin application API requests."""

    server_version = "FootScoresDashboard/1.0"

    def do_GET(self) -> None:
        """Serve a dashboard asset or a read-only API endpoint.

        Args:
            None.

        Returns:
            None.

        Raises:
            OSError: If a requested local file cannot be read.
        """
        route = urlsplit(self.path).path
        if route in STATIC_FILES:
            self._serve_static(route)
        elif route == "/api/config":
            server = cast(DashboardServer, self.server)
            with server.state_lock:
                self._send_json(200, server.config_data)
        elif route == "/api/state":
            server = cast(DashboardServer, self.server)
            with server.state_lock:
                self._send_json(
                    200,
                    {
                        "config": server.config_data,
                        "last_run": server.last_run_result,
                    },
                )
        elif route == "/api/leagues":
            self._serve_league_catalog()
        elif route == "/api/teams":
            self._serve_team_catalog(urlsplit(self.path))
        elif route == "/api/report":
            self._serve_download("output_file", "report")
        elif route == "/api/log":
            self._serve_log_tail()
        elif route == "/api/log/download":
            self._serve_download("log_file", "log")
        else:
            self._send_json(404, {"error": "That dashboard page was not found."})

    def _serve_league_catalog(self) -> None:
        """Return the available ESPN soccer league codes.

        Args:
            None.

        Returns:
            None.

        Raises:
            None.
        """
        server = cast(DashboardServer, self.server)
        try:
            with server.state_lock:
                if server.league_catalog is None:
                    payload = _request_espn_json(
                        ESPN_LEAGUE_INDEX_URL,
                        server.config_data["timeout_seconds"],
                    )
                    (
                        server.league_catalog,
                        server.team_catalogs,
                    ) = _load_uk_league_catalog(
                        payload,
                        server.config_data["timeout_seconds"],
                    )
                league_catalog = server.league_catalog
        except (
            monitor.requests.exceptions.RequestException,
            ValueError,
        ) as error:
            self._send_catalog_error("league list", error)
            return

        self._send_json(200, {"leagues": league_catalog})

    def _serve_team_catalog(self, parsed_url: SplitResult) -> None:
        """Return available active teams for a league selected in the dashboard.

        Args:
            parsed_url: Parsed URL containing the selected league query parameter.

        Returns:
            None.

        Raises:
            None.
        """
        query = parse_qs(parsed_url.query)
        league_values = query.get("league", [])
        if len(league_values) != 1 or not league_values[0]:
            self._send_json(400, {"error": "Choose a league before loading its teams."})
            return
        league_code = league_values[0]

        server = cast(DashboardServer, self.server)
        try:
            with server.state_lock:
                if server.league_catalog is None:
                    payload = _request_espn_json(
                        ESPN_LEAGUE_INDEX_URL,
                        server.config_data["timeout_seconds"],
                    )
                    (
                        server.league_catalog,
                        server.team_catalogs,
                    ) = _load_uk_league_catalog(
                        payload,
                        server.config_data["timeout_seconds"],
                    )
                available_codes = {
                    league["code"] for league in server.league_catalog
                }
                if league_code not in available_codes:
                    self._send_json(
                        404,
                        {"error": "That league code is not available in ESPN's soccer catalog."},
                    )
                    return

                if league_code not in server.team_catalogs:
                    server.team_catalogs[league_code] = _fetch_team_catalog(
                        league_code,
                        server.config_data["timeout_seconds"],
                    )
                team_catalog = server.team_catalogs[league_code]
        except (
            monitor.requests.exceptions.RequestException,
            ValueError,
        ) as error:
            self._send_catalog_error("team list", error)
            return

        self._send_json(200, team_catalog)

    def _send_catalog_error(self, catalog_name: str, error: Exception) -> None:
        """Log an ESPN discovery failure and return a clear dashboard message.

        Args:
            catalog_name: Human-readable name of the requested catalog.
            error: Technical error to include in the application log.

        Returns:
            None.

        Raises:
            None.
        """
        if isinstance(error, monitor.requests.exceptions.Timeout):
            status_code = 504
            message = f"Loading the ESPN {catalog_name} timed out. Please try again."
        elif isinstance(error, monitor.requests.exceptions.ConnectionError):
            status_code = 502
            message = f"Could not connect to ESPN to load the {catalog_name}."
        else:
            status_code = 502
            message = f"Could not load the ESPN {catalog_name}. Please try again."

        LOGGER.error("Could not load ESPN %s: %s", catalog_name, error, exc_info=True)
        self._send_json(status_code, {"error": message})

    def do_POST(self) -> None:
        """Validate and process a dashboard API action.

        Args:
            None.

        Returns:
            None.

        Raises:
            OSError: If a local file cannot be read or written.
        """
        if not self._has_local_host():
            self._send_json(403, {"error": "Requests must come from this computer."})
            return

        route = urlsplit(self.path).path
        if route not in {"/api/config", "/api/run"}:
            self._send_json(404, {"error": "That dashboard action was not found."})
            return

        try:
            request_data = self._read_json_body()
        except ValueError as error:
            self._send_json(400, {"error": str(error)})
            return

        server = cast(DashboardServer, self.server)
        if route == "/api/config":
            self._save_settings(server, request_data)
        else:
            self._run_monitor(server)

    def _read_json_body(self) -> dict:
        """Read a bounded JSON object from the current request.

        Args:
            None.

        Returns:
            The decoded JSON object.

        Raises:
            ValueError: If the body is too large, malformed, or not an object.
        """
        content_type = self.headers.get("Content-Type", "").split(";", 1)[0].strip()
        if content_type != "application/json":
            raise ValueError("Send settings as an application/json request.")

        try:
            content_length = int(self.headers.get("Content-Length", "0"))
        except ValueError as error:
            raise ValueError("The request body length is invalid.") from error
        if content_length < 0 or content_length > MAX_REQUEST_BYTES:
            raise ValueError("The request body is larger than the allowed limit.")

        try:
            request_data = json.loads(self.rfile.read(content_length).decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ValueError("The request body must contain valid UTF-8 JSON.") from error
        if not isinstance(request_data, dict):
            raise ValueError("The request body must be a JSON object.")
        return request_data

    def _save_settings(self, server: DashboardServer, request_data: dict) -> None:
        """Validate and persist settings submitted by the dashboard.

        Args:
            server: Server containing the current validated configuration.
            request_data: New form values.

        Returns:
            None.

        Raises:
            None.
        """
        candidate = dict(server.config_data)
        candidate.update(
            {key: value for key, value in request_data.items() if key in CONFIG_FIELDS}
        )

        try:
            validated_config = monitor.validate_config_data(candidate)
            _validate_web_filenames(validated_config)
            with server.state_lock:
                monitor.save_config(validated_config, str(CONFIG_PATH))
                monitor._configure_logger(validated_config["log_file"])
                server.config_data = validated_config
        except ValueError as error:
            LOGGER.warning("Rejected invalid dashboard settings: %s", error)
            self._send_json(
                400,
                {"error": str(error)},
            )
            return
        except OSError as error:
            LOGGER.error("Could not save dashboard settings: %s", error, exc_info=True)
            self._send_json(
                500,
                {"error": "Settings could not be saved. Check the file permissions."},
            )
            return

        LOGGER.info("Dashboard settings were saved.")
        self._send_json(200, {"config": validated_config, "message": "Settings saved."})

    def _run_monitor(self, server: DashboardServer) -> None:
        """Run the shared monitor with the server's current configuration.

        Args:
            server: Server containing the current validated configuration.

        Returns:
            None.

        Raises:
            None.
        """
        with server.state_lock:
            config = dict(server.config_data)
            try:
                result = monitor.run_monitor(config)
            except monitor.requests.exceptions.Timeout as error:
                return self._send_run_error(
                    504, "The scoreboard request timed out. Check the connection and try again.", error
                )
            except monitor.requests.exceptions.ConnectionError as error:
                return self._send_run_error(
                    502, "Could not connect to ESPN. Check the internet connection and try again.", error
                )
            except monitor.requests.exceptions.HTTPError as error:
                return self._send_run_error(
                    502, "ESPN returned an unsuccessful status. Please try again later.", error
                )
            except monitor.requests.exceptions.JSONDecodeError as error:
                return self._send_run_error(
                    502, "ESPN returned invalid data. Please try again later.", error
                )
            except monitor.requests.exceptions.RequestException as error:
                return self._send_run_error(
                    502, "Could not retrieve scoreboard data from ESPN. Please try again.", error
                )
            except ValueError as error:
                return self._send_run_error(
                    502, "ESPN returned a scoreboard response in an unexpected format.", error
                )
            except OSError as error:
                return self._send_run_error(
                    500, "Could not write the report. Check the configured file name and permissions.", error
                )

            response_data = {
                "league": config["league"],
                "total_found": result["total_found"],
                "matches_written": result["matches_written"],
                "output_path": result["output_path"],
                "generated_at": datetime.now().astimezone().strftime("%Y-%m-%d %H:%M"),
                "matches": result["matches"],
            }
            server.last_run_result = response_data
            self._send_json(200, response_data)

    def _send_run_error(self, status_code: int, message: str, error: Exception) -> None:
        """Log technical run failure and return its friendly message.

        Args:
            status_code: HTTP status code for the failed operation.
            message: User-facing explanation.
            error: Technical exception to record in the log.

        Returns:
            None.

        Raises:
            None.
        """
        LOGGER.error("Dashboard monitor run failed: %s", error, exc_info=True)
        self._send_json(status_code, {"error": message})

    def _secure_configured_path(self, key: str) -> Path:
        """Resolve a configured report or log path within the project folder.

        Args:
            key: Config key naming the requested output file.

        Returns:
            A path under the project root.

        Raises:
            ValueError: If the configured path escapes the project folder.
        """
        path = monitor._resolve_project_path(self.server.config_data[key])
        if not path.resolve().is_relative_to(PROJECT_ROOT):
            raise ValueError(f"{key} must be inside the project folder.")
        return path

    def _serve_download(self, config_key: str, file_kind: str) -> None:
        """Send a configured output file as an attachment.

        Args:
            config_key: Config key holding the requested filename.
            file_kind: User-facing name for the requested output type.

        Returns:
            None.

        Raises:
            OSError: If the file cannot be read.
        """
        server = cast(DashboardServer, self.server)
        try:
            with server.state_lock:
                file_path = self._secure_configured_path(config_key)
                content = file_path.read_bytes()
        except (OSError, ValueError) as error:
            LOGGER.warning("Could not provide dashboard download: %s", error)
            self._send_json(404, {"error": f"No {file_kind} file is available yet."})
            return

        self._send_bytes(
            200,
            content,
            "text/plain; charset=utf-8",
            f'attachment; filename="{file_path.name}"',
        )

    def _serve_log_tail(self) -> None:
        """Return the most recent log entries for the dashboard activity panel.

        Args:
            None.

        Returns:
            None.

        Raises:
            OSError: If the configured log file cannot be read.
        """
        server = cast(DashboardServer, self.server)
        try:
            with server.state_lock:
                log_path = self._secure_configured_path("log_file")
                with log_path.open("r", encoding="utf-8") as log_file:
                    lines = deque(log_file, maxlen=MAX_LOG_LINES)
        except (OSError, ValueError) as error:
            LOGGER.warning("Could not read dashboard activity log: %s", error)
            lines = []
        self._send_json(
            200,
            {"lines": [line.rstrip("\r\n") for line in lines]},
        )

    def _serve_static(self, route: str) -> None:
        """Send one of the allowlisted dashboard assets.

        Args:
            route: URL path matching a static asset.

        Returns:
            None.

        Raises:
            OSError: If a dashboard asset cannot be read.
        """
        filename, content_type = STATIC_FILES[route]
        content = (WEB_ROOT / filename).read_bytes()
        self._send_bytes(200, content, content_type)

    def _send_json(self, status_code: int, response_data: object) -> None:
        """Encode and send a JSON response with browser security headers.

        Args:
            status_code: HTTP status code.
            response_data: JSON-serializable response data.

        Returns:
            None.

        Raises:
            OSError: If the response cannot be written to the client.
        """
        content = json.dumps(response_data, ensure_ascii=False).encode("utf-8")
        self._send_bytes(status_code, content, "application/json; charset=utf-8")

    def _send_bytes(
        self,
        status_code: int,
        content: bytes,
        content_type: str,
        content_disposition: str | None = None,
    ) -> None:
        """Send a byte response with security and content headers.

        Args:
            status_code: HTTP status code.
            content: Response body.
            content_type: MIME type of the body.
            content_disposition: Optional attachment header value.

        Returns:
            None.

        Raises:
            OSError: If the response cannot be written to the client.
        """
        self.send_response(status_code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; object-src 'none'; "
            "base-uri 'none'; frame-ancestors 'none'",
        )
        if content_disposition:
            self.send_header("Content-Disposition", content_disposition)
        self.end_headers()
        self.wfile.write(content)

    def _has_local_host(self) -> bool:
        """Check that the request Host header names a loopback host.

        Args:
            None.

        Returns:
            True when the Host header names localhost or a loopback literal.

        Raises:
            None.
        """
        host_header = self.headers.get("Host", "")
        host_name = host_header.rsplit(":", 1)[0].strip("[]").lower()
        return host_name in {"localhost", "127.0.0.1", "::1"}

    def log_message(self, format_string: str, *args: object) -> None:
        """Route HTTP access messages to the configured application logger.

        Args:
            format_string: Standard HTTP server log format.
            args: Values interpolated into the log message.

        Returns:
            None.

        Raises:
            None.
        """
        LOGGER.debug("%s - %s", self.address_string(), format_string % args)


def main() -> int:
    """Start the dashboard server on the configured loopback port.

    Args:
        None.

    Returns:
        Zero after the server is stopped normally.

    Raises:
        SystemExit: If configuration is invalid.
        OSError: If the logger or server cannot be started.
    """
    config = monitor.load_config(str(CONFIG_PATH))
    try:
        monitor._configure_logger(config["log_file"])
    except OSError as error:
        sys.stderr.write(
            f"Could not open log file '{config['log_file']}'. "
            "Check the folder and file permissions.\n"
        )
        LOGGER.error("Could not start dashboard logging: %s", error)
        return 1

    try:
        _validate_web_filenames(config)
    except ValueError as error:
        LOGGER.error("Invalid dashboard configuration: %s", error)
        sys.stderr.write(f"Could not start dashboard: {error}\n")
        return 2

    test_exit_code = run_startup_tests()
    if test_exit_code:
        return test_exit_code

    try:
        with DashboardServer(
            ("127.0.0.1", config["web_port"]),
            DashboardHandler,
            config,
        ) as server:
            LOGGER.info("Dashboard started at http://127.0.0.1:%s", config["web_port"])
            sys.stdout.write(
                f"Football Match Monitor is available at "
                f"http://127.0.0.1:{config['web_port']}\n"
            )
            server.serve_forever()
    except KeyboardInterrupt:
        LOGGER.info("Dashboard server stopped by user.")
    except OSError as error:
        LOGGER.error("Could not start the dashboard server: %s", error, exc_info=True)
        sys.stderr.write(
            f"Could not start the dashboard on port {config['web_port']}. "
            "Check whether the port is already in use.\n"
        )
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

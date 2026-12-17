"""Offline tests for the local web dashboard."""

import json
import logging
import threading
import urllib.error
import urllib.request
from collections.abc import Iterator
from pathlib import Path
from subprocess import CompletedProcess
from unittest.mock import Mock

import pytest

import football_monitor as monitor
import web_app


def _read_response(url: str, data: dict | None = None) -> tuple[int, dict | str]:
    """Make a local HTTP request and decode its response.

    Args:
        url: Dashboard URL to request.
        data: Optional JSON object to send as a POST body.

    Returns:
        HTTP status code and decoded JSON or text response.

    Raises:
        OSError: If the local server cannot be reached.
        json.JSONDecodeError: If a JSON response is malformed.
    """
    request_data = None if data is None else json.dumps(data).encode("utf-8")
    request = urllib.request.Request(
        url,
        data=request_data,
        headers={"Content-Type": "application/json"} if request_data else {},
        method="POST" if request_data else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=3) as response:
            body = response.read().decode("utf-8")
            content_type = response.headers.get_content_type()
            return response.status, json.loads(body) if content_type == "application/json" else body
    except urllib.error.HTTPError as error:
        body = error.read().decode("utf-8")
        return error.code, json.loads(body)


@pytest.fixture
def dashboard_server(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> Iterator[tuple[str, web_app.DashboardServer]]:
    """Start an isolated dashboard server using only temporary output files.

    Args:
        monkeypatch: Pytest helper used to isolate project paths.
        tmp_path: Temporary directory for all configuration and output files.

    Yields:
        Local dashboard URL and the running test server.

    Raises:
        OSError: If the local server cannot bind.
    """
    monkeypatch.setattr(web_app, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(web_app, "CONFIG_PATH", tmp_path / "config.json")
    monkeypatch.setattr(
        monitor,
        "_resolve_project_path",
        lambda value: Path(value) if Path(value).is_absolute() else tmp_path / value,
    )
    config = monitor.validate_config_data(
        {
            "league": "sco.1",
            "team_filter": "Celtic",
            "output_file": "football_report.txt",
            "status_filter": "all",
            "log_file": "automation.log",
            "timeout_seconds": 10,
            "web_port": 8765,
        }
    )
    monitor._configure_logger(config["log_file"])
    server = web_app.DashboardServer(
        ("127.0.0.1", 0),
        web_app.DashboardHandler,
        config,
    )
    server_thread = threading.Thread(target=server.serve_forever)
    server_thread.start()
    base_url = f"http://127.0.0.1:{server.server_address[1]}"

    try:
        yield base_url, server
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=3)
        for handler in monitor.LOGGER.handlers[:]:
            monitor.LOGGER.removeHandler(handler)
            handler.close()
        monitor.LOGGER.setLevel(logging.WARNING)


def test_dashboard_root_serves_local_html(
    dashboard_server: tuple[str, web_app.DashboardServer],
) -> None:
    """Verify that the dashboard serves its HTML from the local server.

    Args:
        dashboard_server: Running isolated dashboard server.

    Returns:
        None.

    Raises:
        AssertionError: If the HTML response is not successful.
    """
    base_url, _ = dashboard_server

    status_code, response_body = _read_response(base_url)

    assert status_code == 200
    assert isinstance(response_body, str)
    assert "Your matchday" in response_body


def test_dashboard_loads_leagues_and_the_selected_leagues_teams(
    dashboard_server: tuple[str, web_app.DashboardServer],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify league codes and team choices come from the matching ESPN endpoints.

    Args:
        dashboard_server: Running isolated dashboard server.
        monkeypatch: Pytest helper used to mock both ESPN discovery requests.

    Returns:
        None.

    Raises:
        AssertionError: If league/team choices are incomplete or misrouted.
    """
    base_url, _ = dashboard_server
    league_payload = {
        "items": [
            {"$ref": "http://sports.core.api.espn.com/v2/sports/soccer/leagues/eng.1"},
            {"$ref": "http://sports.core.api.espn.com/v2/sports/soccer/leagues/eng.w.1"},
            {"$ref": "http://sports.core.api.espn.com/v2/sports/soccer/leagues/sco.1"},
            {"$ref": "http://sports.core.api.espn.com/v2/sports/soccer/leagues/eng.2"},
            {"$ref": "http://sports.core.api.espn.com/v2/sports/soccer/leagues/usa.1"},
            {"$ref": "http://sports.core.api.espn.com/v2/sports/soccer/leagues/fifa.world"},
        ]
    }

    def create_response(payload: dict) -> Mock:
        """Create a successful mocked ESPN response.

        Args:
            payload: JSON object to return from the mocked response.

        Returns:
            Mock response with status 200 and the supplied JSON.

        Raises:
            None.
        """
        response = Mock(status_code=200)
        response.json.return_value = payload
        return response

    def respond_to_espn_request(url: str, timeout: int | float) -> Mock:
        """Return league or team data according to the requested ESPN URL.

        Args:
            url: ESPN endpoint requested by the dashboard.
            timeout: HTTP timeout passed by the dashboard.

        Returns:
            A mocked response containing endpoint-specific data.

        Raises:
            None.
        """
        if timeout != 10:
            raise AssertionError("Dashboard discovery requests should use the configured timeout.")
        if url == web_app.ESPN_LEAGUE_INDEX_URL:
            return create_response(league_payload)
        league_code = url.split("/soccer/", 1)[1].split("/teams", 1)[0]
        if league_code == "eng.2":
            teams = []
            league_name = "English League Two"
        elif league_code == "sco.1":
            teams = [
                {"team": {"displayName": "Celtic", "isActive": True}},
                {"team": {"displayName": "Old Club", "isActive": False}},
            ]
            league_name = "Scottish Premiership"
        else:
            teams = [{"team": {"displayName": "Example FC", "isActive": True}}]
            league_name = "Example English League"
        return create_response(
            {
                "sports": [
                    {
                        "leagues": [
                            {"name": league_name, "teams": teams}
                        ]
                    }
                ]
            }
        )

    request_mock = Mock(side_effect=respond_to_espn_request)
    monkeypatch.setattr(monitor.requests, "get", request_mock)

    league_status, league_data = _read_response(f"{base_url}/api/leagues")
    teams_status, teams_data = _read_response(f"{base_url}/api/teams?league=sco.1")

    assert league_status == 200
    assert [league["code"] for league in league_data["leagues"]] == [
        "eng.1",
        "eng.w.1",
        "sco.1",
    ]
    assert {
        (league["code"], league["name"])
        for league in league_data["leagues"]
    } == {
        ("eng.1", "Example English League"),
        ("eng.w.1", "Example English League"),
        ("sco.1", "Scottish Premiership"),
    }
    assert teams_status == 200
    assert teams_data["name"] == "Scottish Premiership"
    assert teams_data["teams"] == ["Celtic"]
    request_urls = {request_call.args[0] for request_call in request_mock.call_args_list}
    assert web_app.ESPN_LEAGUE_INDEX_URL in request_urls
    assert web_app.ESPN_TEAMS_URL.format(league="eng.2") in request_urls
    assert web_app.ESPN_TEAMS_URL.format(league="sco.1") in request_urls


def test_dashboard_settings_reject_path_outside_project(
    dashboard_server: tuple[str, web_app.DashboardServer],
) -> None:
    """Verify that dashboard settings cannot write output outside its folder.

    Args:
        dashboard_server: Running isolated dashboard server.

    Returns:
        None.

    Raises:
        AssertionError: If the unsafe filename is accepted.
    """
    base_url, _ = dashboard_server
    settings = {
        "league": "sco.1",
        "team_filter": "Celtic",
        "output_file": "..\\outside.txt",
        "status_filter": "all",
        "log_file": "automation.log",
        "timeout_seconds": 10,
    }

    status_code, response_data = _read_response(f"{base_url}/api/config", settings)

    assert status_code == 400
    assert "must be a filename" in response_data["error"]


def test_dashboard_settings_save_persists_values(
    dashboard_server: tuple[str, web_app.DashboardServer],
    tmp_path: Path,
) -> None:
    """Verify valid dashboard settings are saved for later monitor runs.

    Args:
        dashboard_server: Running isolated dashboard server.
        tmp_path: Temporary directory containing the saved config.

    Returns:
        None.

    Raises:
        AssertionError: If settings are not persisted.
    """
    base_url, _ = dashboard_server
    settings = {
        "league": "eng.1",
        "team_filter": "",
        "output_file": "match_report.txt",
        "status_filter": "scheduled",
        "log_file": "monitor.log",
        "timeout_seconds": 8,
    }

    status_code, response_data = _read_response(f"{base_url}/api/config", settings)
    saved_config = json.loads((tmp_path / "config.json").read_text(encoding="utf-8"))

    assert status_code == 200
    assert response_data["config"]["league"] == "eng.1"
    assert response_data["config"]["team_filter"] == ""
    assert saved_config["team_filter"] == ""
    assert saved_config["status_filter"] == "scheduled"
    assert saved_config["timeout_seconds"] == 8


def test_startup_test_runner_saves_unique_complete_reports(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify each startup test run saves its full pytest output to a new file.

    Args:
        monkeypatch: Pytest helper used to isolate the test runner.
        tmp_path: Temporary directory for generated result files.

    Returns:
        None.

    Raises:
        AssertionError: If the result report or unique-file behavior is incorrect.
    """
    results_directory = tmp_path / "test_files"
    monkeypatch.setattr(web_app, "PROJECT_ROOT", tmp_path)
    monkeypatch.setattr(web_app, "TEST_RESULTS_DIR", results_directory)
    process_result = CompletedProcess(
        args=[],
        returncode=0,
        stdout="test_one PASSED\ntest_two PASSED\n2 passed",
        stderr="",
    )
    run_mock = Mock(return_value=process_result)
    monkeypatch.setattr(web_app.subprocess, "run", run_mock)

    first_exit_code = web_app.run_startup_tests()
    second_exit_code = web_app.run_startup_tests()
    report_paths = list(results_directory.glob("test_results_*.txt"))

    assert first_exit_code == 0
    assert second_exit_code == 0
    assert len(report_paths) == 2
    assert "test_one PASSED" in report_paths[0].read_text(encoding="utf-8")
    assert "2 passed" in report_paths[1].read_text(encoding="utf-8")
    assert run_mock.call_args.kwargs["cwd"] == tmp_path


def test_dashboard_does_not_start_when_startup_tests_fail(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify a failing startup test run prevents the web server from starting.

    Args:
        monkeypatch: Pytest helper used to replace config, logging, and tests.

    Returns:
        None.

    Raises:
        AssertionError: If main() starts the server after failed tests.
    """
    config = {
        "league": "sco.1",
        "team_filter": "Celtic",
        "output_file": "football_report.txt",
        "status_filter": "all",
        "log_file": "automation.log",
        "timeout_seconds": 10,
        "web_port": 8765,
    }
    monkeypatch.setattr(monitor, "load_config", Mock(return_value=config))
    monkeypatch.setattr(monitor, "_configure_logger", Mock(return_value=None))
    monkeypatch.setattr(web_app, "run_startup_tests", lambda: 1)

    exit_code = web_app.main()

    assert exit_code == 1


def test_dashboard_run_uses_fixture_and_creates_report(
    dashboard_server: tuple[str, web_app.DashboardServer],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify that the dashboard runs the shared monitor without live HTTP.

    Args:
        dashboard_server: Running isolated dashboard server.
        monkeypatch: Pytest helper used to mock the ESPN request.
        tmp_path: Temporary directory where the report is written.

    Returns:
        None.

    Raises:
        AssertionError: If the report or response does not match the fixture.
    """
    base_url, _ = dashboard_server
    fixture_path = Path(__file__).parent / "fixtures" / "sample_scoreboard.json"
    sample_payload = json.loads(fixture_path.read_text(encoding="utf-8"))
    response = Mock(status_code=200)
    response.json.return_value = sample_payload
    monkeypatch.setattr(monitor.requests, "get", Mock(return_value=response))

    status_code, response_data = _read_response(f"{base_url}/api/run", {})

    report_path = tmp_path / "football_report.txt"
    report_text = report_path.read_text(encoding="utf-8")
    assert status_code == 200
    assert response_data["total_found"] == 3
    assert response_data["matches_written"] == 1
    assert "Celtic" in report_text

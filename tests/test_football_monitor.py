"""Offline tests for football_monitor.py."""

import json
from pathlib import Path
from unittest.mock import Mock

import pytest

import football_monitor as monitor


def _load_sample_payload() -> dict:
    """Load the recorded ESPN scoreboard response used by offline tests.

    Args:
        None.

    Returns:
        The fixture JSON object.

    Raises:
        OSError: If the fixture cannot be read.
        json.JSONDecodeError: If the fixture is invalid JSON.
    """
    fixture_path = Path(__file__).parent / "fixtures" / "sample_scoreboard.json"
    with fixture_path.open("r", encoding="utf-8") as fixture_file:
        return json.load(fixture_file)


def _patch_main_config(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> dict:
    """Provide temporary output paths and settings for a main() test.

    Args:
        monkeypatch: Pytest helper used to replace config loading.
        tmp_path: Temporary directory used for report and log output.

    Returns:
        A complete configuration dictionary for the test.

    Raises:
        None.
    """
    config = {
        "league": "sco.1",
        "team_filter": "Celtic",
        "output_file": str(tmp_path / "football_report.txt"),
        "status_filter": "all",
        "log_file": str(tmp_path / "automation.log"),
        "timeout_seconds": 10,
    }
    monkeypatch.setattr(monitor, "load_config", lambda: config)
    return config


def test_fetch_scoreboard_sco_league_uses_expected_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that the Scottish league code is substituted into the API URL.

    Args:
        monkeypatch: Pytest helper used to mock requests.get.

    Returns:
        None.

    Raises:
        AssertionError: If the URL or timeout is incorrect.
    """
    response = Mock(status_code=200)
    response.json.return_value = _load_sample_payload()
    request_mock = Mock(return_value=response)
    monkeypatch.setattr(monitor.requests, "get", request_mock)

    monitor.fetch_scoreboard({"league": "sco.1", "timeout_seconds": 10})

    request_mock.assert_called_once_with(
        "https://site.api.espn.com/apis/site/v2/sports/soccer/sco.1/scoreboard",
        timeout=10,
    )


def test_parse_matches_sample_fixture_returns_three_events() -> None:
    """Verify that all three recorded live-shape events are parsed.

    Args:
        None.

    Returns:
        None.

    Raises:
        AssertionError: If the fixture does not produce three matches.
    """
    matches = monitor.parse_matches(_load_sample_payload())

    assert [
        (
            match["home_team"],
            match["away_team"],
            match["is_completed"],
            match["status_state"],
        )
        for match in matches
    ] == [
        ("Aberdeen", "Heart of Midlothian", True, "post"),
        ("Celtic", "Dundee", True, "post"),
        ("Dundee United", "Kilmarnock", False, "pre"),
    ]


def test_fetch_scoreboard_eng_league_uses_expected_url(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Verify that the English league code is substituted into the API URL.

    Args:
        monkeypatch: Pytest helper used to mock requests.get.

    Returns:
        None.

    Raises:
        AssertionError: If the URL or timeout is incorrect.
    """
    response = Mock(status_code=200)
    response.json.return_value = _load_sample_payload()
    request_mock = Mock(return_value=response)
    monkeypatch.setattr(monitor.requests, "get", request_mock)

    monitor.fetch_scoreboard({"league": "eng.1", "timeout_seconds": 10})

    request_mock.assert_called_once_with(
        "https://site.api.espn.com/apis/site/v2/sports/soccer/eng.1/scoreboard",
        timeout=10,
    )


def test_filter_matches_valid_team_returns_only_matching_events() -> None:
    """Verify case-insensitive team filtering uses a substring match.

    Args:
        None.

    Returns:
        None.

    Raises:
        AssertionError: If a non-Celtic match is included or Celtic is omitted.
    """
    matches = monitor.parse_matches(_load_sample_payload())

    filtered_matches = monitor.filter_matches(matches, "cElTi", "all")

    assert [
        (match["home_team"], match["away_team"]) for match in filtered_matches
    ] == [("Celtic", "Dundee")]


def test_filter_matches_empty_team_returns_every_event() -> None:
    """Verify that an empty team selection does not exclude any events.

    Args:
        None.

    Returns:
        None.

    Raises:
        AssertionError: If the empty team filter excludes a fixture.
    """
    matches = monitor.parse_matches(_load_sample_payload())

    filtered_matches = monitor.filter_matches(matches, "", "all")

    assert filtered_matches == matches


def test_filter_matches_completed_status_returns_only_completed_events() -> None:
    """Verify that the completed filter excludes scheduled fixtures.

    Args:
        None.

    Returns:
        None.

    Raises:
        AssertionError: If a non-completed event is returned.
    """
    matches = monitor.parse_matches(_load_sample_payload())

    filtered_matches = monitor.filter_matches(matches, "", "completed")

    assert [
        match["home_team"] for match in filtered_matches
    ] == ["Aberdeen", "Celtic"]


def test_filter_matches_scheduled_status_returns_not_started_events() -> None:
    """Verify that the scheduled filter returns pre-game fixtures only.

    Args:
        None.

    Returns:
        None.

    Raises:
        AssertionError: If a completed event is returned as scheduled.
    """
    matches = monitor.parse_matches(_load_sample_payload())

    filtered_matches = monitor.filter_matches(matches, "", "scheduled")

    assert [
        (match["home_team"], match["away_team"]) for match in filtered_matches
    ] == [("Dundee United", "Kilmarnock")]


def test_main_unknown_team_writes_empty_report(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify that an unknown team produces an empty but written report.

    Args:
        monkeypatch: Pytest helper used to mock config and API access.
        tmp_path: Temporary directory for the report and log.

    Returns:
        None.

    Raises:
        AssertionError: If the run fails or the report is missing its empty result.
    """
    config = _patch_main_config(monkeypatch, tmp_path)
    config["team_filter"] = "Unknown team"
    response = Mock(status_code=200)
    response.json.return_value = _load_sample_payload()
    monkeypatch.setattr(monitor.requests, "get", Mock(return_value=response))

    exit_code = monitor.main()

    report_path = Path(config["output_file"])
    assert exit_code == 0
    assert report_path.is_file()
    assert "No matches matched the configured filters." in report_path.read_text(
        encoding="utf-8"
    )


def test_load_config_missing_file_exits_2(tmp_path: Path) -> None:
    """Verify that a missing configuration exits with code 2.

    Args:
        tmp_path: Temporary directory containing no config file.

    Returns:
        None.

    Raises:
        AssertionError: If the exit code is not 2.
    """
    missing_config_path = tmp_path / "config.json"

    with pytest.raises(SystemExit) as exit_info:
        monitor.load_config(str(missing_config_path))

    assert exit_info.value.code == 2


def test_main_api_malformed_json_returns_1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify that malformed API JSON is handled as a runtime failure.

    Args:
        monkeypatch: Pytest helper used to mock config and API access.
        tmp_path: Temporary directory for the log file.

    Returns:
        None.

    Raises:
        AssertionError: If main() does not return the runtime error code.
    """
    _patch_main_config(monkeypatch, tmp_path)
    response = Mock(status_code=200)
    response.json.side_effect = monitor.requests.exceptions.JSONDecodeError(
        "invalid JSON",
        "{",
        0,
    )
    monkeypatch.setattr(monitor.requests, "get", Mock(return_value=response))

    exit_code = monitor.main()

    assert exit_code == 1


def test_main_api_http_404_returns_1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify that an HTTP 404 response is handled as a runtime failure.

    Args:
        monkeypatch: Pytest helper used to mock config and API access.
        tmp_path: Temporary directory for the log file.

    Returns:
        None.

    Raises:
        AssertionError: If main() does not return the runtime error code.
    """
    _patch_main_config(monkeypatch, tmp_path)
    response = Mock(status_code=404)
    monkeypatch.setattr(monitor.requests, "get", Mock(return_value=response))

    exit_code = monitor.main()

    assert exit_code == 1


def test_main_api_timeout_returns_1(
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    """Verify that a network timeout is handled as a runtime failure.

    Args:
        monkeypatch: Pytest helper used to mock config and API access.
        tmp_path: Temporary directory for the log file.

    Returns:
        None.

    Raises:
        AssertionError: If main() does not return the runtime error code.
    """
    _patch_main_config(monkeypatch, tmp_path)
    request_mock = Mock(
        side_effect=monitor.requests.exceptions.Timeout("request timed out")
    )
    monkeypatch.setattr(monitor.requests, "get", request_mock)

    exit_code = monitor.main()

    assert exit_code == 1

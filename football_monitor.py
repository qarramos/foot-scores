"""Retrieve, filter, and report football matches from ESPN's scoreboard API.

Run this script with Python 3.11 or newer from any working directory. It requires
the requests package and a config.json file in the project folder.
"""

import json
import logging
import sys
from datetime import datetime
from pathlib import Path
from typing import NoReturn

import requests

API_BASE_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/scoreboard"
)
DEFAULT_STATUS_FILTER = "all"
DEFAULT_LOG_FILE = "automation.log"
DEFAULT_TIMEOUT_SECONDS = 10
DEFAULT_WEB_PORT = 8765
VALID_STATUS_FILTERS = ("all", "completed", "scheduled")
REPORT_SEPARATOR = "--------------------------------------------------"
LOGGER = logging.getLogger(__name__)


def _resolve_project_path(path: str) -> Path:
    """Resolve a relative path from the project folder.

    Args:
        path: Absolute path or path relative to this script's folder.

    Returns:
        The resolved filesystem path.

    Raises:
        None.
    """
    file_path = Path(path)
    if not file_path.is_absolute():
        file_path = Path(__file__).resolve().parent / file_path
    return file_path


def _log_config_error(path: str, problem: str, exit_code: int = 2) -> None:
    """Append a pre-configuration failure to the default log beside its path.

    Args:
        path: Configuration or log file path related to the error.
        problem: Technical detail to record in the log.
        exit_code: Process exit code to record after the error.

    Returns:
        None.

    Raises:
        None.
    """
    log_path = Path(path).parent / DEFAULT_LOG_FILE
    try:
        file_handler = logging.FileHandler(log_path, mode="a", encoding="utf-8")
    except OSError as error:
        LOGGER.error("Could not open configuration error log '%s': %s", log_path, error)
        return

    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(
        logging.Formatter(
            "%(asctime)s | %(levelname)-8s | %(message)s",
            datefmt="%Y-%m-%d %H:%M:%S",
        )
    )
    previous_level = LOGGER.level
    previous_propagate = LOGGER.propagate
    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False
    LOGGER.addHandler(file_handler)
    try:
        LOGGER.error("Configuration file '%s': %s", path, problem)
        LOGGER.info("Script finished with exit code %s", exit_code)
    finally:
        LOGGER.removeHandler(file_handler)
        file_handler.close()
        LOGGER.setLevel(previous_level)
        LOGGER.propagate = previous_propagate


def _exit_config_error(
    path: str,
    problem: str,
    technical_detail: str | None = None,
) -> NoReturn:
    """Display a configuration error and exit with the configuration error code.

    Args:
        path: Configuration file path named in the message.
        problem: Plain-English description of the configuration problem.
        technical_detail: Optional technical cause to include in the log.

    Returns:
        None.

    Raises:
        SystemExit: Always, with exit code 2.
    """
    _log_config_error(path, technical_detail or problem)
    sys.stderr.write(f"Could not load {path} — {problem}\n")
    raise SystemExit(2)


def validate_config_data(config_data: object) -> dict:
    """Apply defaults and validate settings supplied by a file or web form.

    Args:
        config_data: Unvalidated configuration object.

    Returns:
        A validated configuration dictionary with optional defaults applied.

    Raises:
        ValueError: If the object is missing required settings or has invalid values.
    """
    if not isinstance(config_data, dict):
        raise ValueError("The top-level configuration value must be an object.")

    required_keys = ("league", "team_filter", "output_file")
    for key in required_keys:
        if key not in config_data:
            raise ValueError(f"Required setting '{key}' is missing.")
        if not isinstance(config_data[key], str):
            raise ValueError(f"Setting '{key}' must be a string.")

    if not config_data["league"].strip():
        raise ValueError("Setting 'league' must not be empty.")

    defaults = {
        "status_filter": DEFAULT_STATUS_FILTER,
        "log_file": DEFAULT_LOG_FILE,
        "timeout_seconds": DEFAULT_TIMEOUT_SECONDS,
        "web_port": DEFAULT_WEB_PORT,
    }
    for key, default_value in defaults.items():
        if key not in config_data:
            config_data[key] = default_value

    for key in ("status_filter", "log_file"):
        if not isinstance(config_data[key], str):
            raise ValueError(f"Setting '{key}' must be a string.")

    if config_data["status_filter"] not in VALID_STATUS_FILTERS:
        valid_statuses = ", ".join(VALID_STATUS_FILTERS)
        raise ValueError(
            f"Setting 'status_filter' must be one of: {valid_statuses}."
        )

    timeout_seconds = config_data["timeout_seconds"]
    if (
        isinstance(timeout_seconds, bool)
        or not isinstance(timeout_seconds, (int, float))
        or timeout_seconds <= 0
    ):
        raise ValueError("Setting 'timeout_seconds' must be a positive number.")

    web_port = config_data["web_port"]
    if (
        isinstance(web_port, bool)
        or not isinstance(web_port, int)
        or not 1 <= web_port <= 65535
    ):
        raise ValueError("Setting 'web_port' must be an integer from 1 to 65535.")

    return config_data


def load_config(path: str = "config.json") -> dict:
    """Read, default, and validate the application configuration once.

    Args:
        path: Configuration file path, relative to the project folder by default.

    Returns:
        The validated configuration dictionary with optional defaults applied.

    Raises:
        SystemExit: If the file is missing, invalid, or contains invalid settings.
    """
    config_path = _resolve_project_path(path)
    try:
        with config_path.open("r", encoding="utf-8") as config_file:
            config_data = json.load(config_file)
    except FileNotFoundError:
        _exit_config_error(
            str(config_path),
            "the file was not found. Create config.json in the project folder.",
            "The configuration file was not found.",
        )
    except json.JSONDecodeError as error:
        _exit_config_error(
            str(config_path),
            f"the JSON is invalid near line {error.lineno}, column {error.colno}.",
            str(error),
        )
    except UnicodeDecodeError:
        _exit_config_error(
            str(config_path),
            "the file is not valid UTF-8. Save it as UTF-8 JSON and try again.",
            "The configuration file could not be decoded as UTF-8.",
        )
    except OSError as error:
        _exit_config_error(
            str(config_path),
            "the file could not be read. Check its permissions.",
            str(error),
        )

    try:
        return validate_config_data(config_data)
    except ValueError as error:
        _exit_config_error(str(config_path), str(error), str(error))


def save_config(config_data: dict, path: str = "config.json") -> dict:
    """Validate and persist configuration settings.

    Args:
        config_data: Configuration values to validate and save.
        path: Destination configuration file path.

    Returns:
        The validated configuration dictionary saved to disk.

    Raises:
        ValueError: If a configuration value is invalid.
        OSError: If the configuration file cannot be written.
    """
    validated_config = validate_config_data(config_data)
    config_path = _resolve_project_path(path)
    config_path.write_text(
        json.dumps(validated_config, indent=4) + "\n",
        encoding="utf-8",
    )
    return validated_config


def _configure_logger(log_file: str) -> None:
    """Configure append-only file logging and warning-level console logging.

    Args:
        log_file: Log filename from the validated configuration.

    Returns:
        None.

    Raises:
        OSError: If the log file cannot be opened.
    """
    formatter = logging.Formatter(
        "%(asctime)s | %(levelname)-8s | %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = logging.FileHandler(
        _resolve_project_path(log_file),
        mode="a",
        encoding="utf-8",
    )
    file_handler.setLevel(logging.INFO)
    file_handler.setFormatter(formatter)

    console_handler = logging.StreamHandler()
    console_handler.setLevel(logging.WARNING)
    console_handler.setFormatter(formatter)
    console_handler.addFilter(lambda record: record.levelno < logging.ERROR)

    for handler in LOGGER.handlers[:]:
        LOGGER.removeHandler(handler)
        handler.close()

    LOGGER.setLevel(logging.INFO)
    LOGGER.propagate = False
    LOGGER.addHandler(file_handler)
    LOGGER.addHandler(console_handler)


def fetch_scoreboard(config: dict) -> dict:
    """Fetch and decode the configured league's scoreboard.

    Args:
        config: Validated runtime settings.

    Returns:
        The decoded scoreboard JSON object.

    Raises:
        requests.exceptions.Timeout: If the request times out.
        requests.exceptions.ConnectionError: If ESPN cannot be reached.
        requests.exceptions.HTTPError: If ESPN returns a non-200 status.
        requests.exceptions.JSONDecodeError: If the response is not valid JSON.
        ValueError: If the decoded JSON is not an object.
    """
    scoreboard_url = API_BASE_URL.format(league=config["league"])
    response = requests.get(
        scoreboard_url,
        timeout=config["timeout_seconds"],
    )
    if response.status_code != 200:
        raise requests.exceptions.HTTPError(
            f"Unexpected HTTP status code: {response.status_code}",
            response=response,
        )

    scoreboard = response.json()
    if not isinstance(scoreboard, dict):
        raise ValueError("The scoreboard response is not a JSON object.")

    return scoreboard


def parse_matches(payload: dict) -> list[dict]:
    """Extract match details from an ESPN scoreboard payload.

    Args:
        payload: Decoded JSON object returned by the scoreboard API.

    Returns:
        Match dictionaries containing the required report data and status metadata.

    Raises:
        None.
    """
    events = payload.get("events")
    if not isinstance(events, list):
        LOGGER.warning(
            'Skipping scoreboard data because the "events" field is missing or invalid.'
        )
        return []

    match_list = []
    for event_index, event in enumerate(events):
        if not isinstance(event, dict):
            LOGGER.warning(
                "Skipping event %s because the event object is invalid.",
                event_index,
            )
            continue

        competitions = event.get("competitions")
        if not isinstance(competitions, list) or not competitions:
            LOGGER.warning(
                "Skipping event %s because the 'competitions' field is missing.",
                event_index,
            )
            continue

        competition = competitions[0]
        if not isinstance(competition, dict):
            LOGGER.warning(
                "Skipping event %s because the 'competitions[0]' field is invalid.",
                event_index,
            )
            continue

        event_date = event.get("date")
        status_data = competition.get("status")
        status_type = status_data.get("type") if isinstance(status_data, dict) else None
        match_status = (
            status_type.get("description")
            if isinstance(status_type, dict)
            else None
        )
        is_completed = (
            status_type.get("completed")
            if isinstance(status_type, dict)
            else None
        )
        status_state = (
            status_type.get("state")
            if isinstance(status_type, dict)
            else None
        )
        competitors = competition.get("competitors")
        if not isinstance(event_date, str) or not event_date:
            LOGGER.warning(
                "Skipping event %s because the 'date' field is missing.",
                event_index,
            )
            continue
        if not isinstance(match_status, str) or not match_status:
            LOGGER.warning(
                "Skipping event %s because 'status.type.description' is missing.",
                event_index,
            )
            continue
        if not isinstance(is_completed, bool) or not isinstance(status_state, str):
            LOGGER.warning(
                "Skipping event %s because 'status.type.completed' or "
                "'status.type.state' is missing.",
                event_index,
            )
            continue
        if not isinstance(competitors, list):
            LOGGER.warning(
                "Skipping event %s because the 'competitors' field is missing.",
                event_index,
            )
            continue

        home_competitor = None
        away_competitor = None
        has_invalid_competitor = False
        for competitor in competitors:
            if not isinstance(competitor, dict):
                has_invalid_competitor = True
                break

            home_away = competitor.get("homeAway")
            if home_away == "home":
                home_competitor = competitor
            elif home_away == "away":
                away_competitor = competitor

        if has_invalid_competitor or home_competitor is None or away_competitor is None:
            LOGGER.warning(
                "Skipping event %s because a 'competitors[].homeAway' value is missing.",
                event_index,
            )
            continue

        home_team_data = home_competitor.get("team")
        away_team_data = away_competitor.get("team")
        home_team = (
            home_team_data.get("displayName")
            if isinstance(home_team_data, dict)
            else None
        )
        away_team = (
            away_team_data.get("displayName")
            if isinstance(away_team_data, dict)
            else None
        )
        if (
            not isinstance(home_team, str)
            or not home_team
            or not isinstance(away_team, str)
            or not away_team
        ):
            LOGGER.warning(
                "Skipping event %s because a 'team.displayName' field is missing.",
                event_index,
            )
            continue

        try:
            kickoff = datetime.fromisoformat(
                event_date.replace("Z", "+00:00")
            ).strftime("%Y-%m-%d %H:%M")
        except ValueError:
            kickoff = "Unknown"
            LOGGER.warning(
                "Event %s has an invalid 'date' field; displaying Unknown.",
                event_index,
            )

        home_score = home_competitor.get("score")
        away_score = away_competitor.get("score")
        match_list.append(
            {
                "home_team": home_team,
                "away_team": away_team,
                "status": match_status,
                "home_score": str(home_score) if home_score is not None else "N/A",
                "away_score": str(away_score) if away_score is not None else "N/A",
                "kickoff": kickoff,
                "is_completed": is_completed,
                "status_state": status_state,
            }
        )

    return match_list


def filter_matches(matches: list[dict], team: str, status: str) -> list[dict]:
    """Filter matches by team name and completion status.

    Args:
        matches: Parsed scoreboard matches in their original order.
        team: Case-insensitive substring to find in either team name; empty disables it.
        status: One of "all", "completed", or "scheduled".

    Returns:
        Matches that satisfy both filters, in their original order.

    Raises:
        ValueError: If status is not one of the three valid options.
    """
    status_filter = status.casefold()
    if status_filter not in VALID_STATUS_FILTERS:
        valid_statuses = ", ".join(VALID_STATUS_FILTERS)
        raise ValueError(f"Invalid status '{status}'. Choose one of: {valid_statuses}.")

    team_filter = team.casefold()
    filtered_matches = []
    for match in matches:
        home_team = match.get("home_team")
        away_team = match.get("away_team")
        has_matching_team = (
            not team_filter
            or (isinstance(home_team, str) and team_filter in home_team.casefold())
            or (isinstance(away_team, str) and team_filter in away_team.casefold())
        )
        if not has_matching_team:
            continue

        if status_filter == "completed" and match.get("is_completed") is not True:
            continue
        if status_filter == "scheduled" and match.get("status_state") != "pre":
            continue

        filtered_matches.append(match)

    return filtered_matches


def format_match(match: dict) -> str:
    """Format one parsed match as a readable text block.

    Args:
        match: Parsed match details.

    Returns:
        A three-line summary of the teams, score, status, and kick-off.

    Raises:
        None.
    """
    home_team = match.get("home_team")
    away_team = match.get("away_team")
    status = match.get("status")
    kickoff = match.get("kickoff")
    home_score = match.get("home_score")
    away_score = match.get("away_score")

    if not isinstance(home_team, str) or not home_team:
        home_team = "Unknown"
    if not isinstance(away_team, str) or not away_team:
        away_team = "Unknown"
    if not isinstance(status, str) or not status:
        status = "Unknown"
    if not isinstance(kickoff, str) or not kickoff:
        kickoff = "Unknown"
    if not isinstance(home_score, (str, int, float)) or not str(home_score):
        home_score = "N/A"
    if not isinstance(away_score, (str, int, float)) or not str(away_score):
        away_score = "N/A"

    return (
        f"{home_team} {home_score} - {away_score} {away_team}\n"
        f"  Status: {status}\n"
        f"  Kick-off: {kickoff}"
    )


def write_report(matches: list[dict], config: dict, total_found: int) -> None:
    """Write the full match report, replacing any previous report.

    Args:
        matches: Matches that passed the configured filters.
        config: Validated configuration settings.
        total_found: Number of events returned by the scoreboard API.

    Returns:
        None.

    Raises:
        OSError: If the report cannot be written.
    """
    team_filter = config["team_filter"] or "all"
    status_filter = config["status_filter"]
    report_lines = [
        "Football Match Report",
        f"League: {config['league']}",
        f"Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
        f"Filters: team={team_filter}, status={status_filter}",
        REPORT_SEPARATOR,
    ]

    if matches:
        for match_index, match in enumerate(matches):
            if match_index:
                report_lines.append("")
            report_lines.append(format_match(match))
    else:
        report_lines.append("No matches matched the configured filters.")

    report_lines.extend(
        [
            REPORT_SEPARATOR,
            f"Matches found: {total_found} | Matches written: {len(matches)}",
        ]
    )

    output_path = _resolve_project_path(config["output_file"])
    output_path.write_text("\n".join(report_lines) + "\n", encoding="utf-8")


def run_monitor(config: dict) -> dict:
    """Fetch, filter, and write matches using validated settings.

    Args:
        config: Validated runtime settings.

    Returns:
        Run counts, filtered matches, and the report path.

    Raises:
        requests.exceptions.RequestException: If the ESPN request fails.
        ValueError: If the API response or filters are invalid.
        OSError: If the report cannot be written.
    """
    LOGGER.info("Script started with configuration: %s", config)
    LOGGER.info("League selected: %s", config["league"])

    scoreboard = fetch_scoreboard(config)
    events = scoreboard.get("events")
    if not isinstance(events, list):
        raise ValueError('The scoreboard response did not contain an "events" list.')

    matches = parse_matches(scoreboard)
    filtered_matches = filter_matches(
        matches,
        config["team_filter"],
        config["status_filter"],
    )
    total_found = len(events)
    LOGGER.info("Matches retrieved from the API: %s", total_found)
    LOGGER.info("Matches remaining after filtering: %s", len(filtered_matches))

    write_report(filtered_matches, config, total_found)
    output_path = _resolve_project_path(config["output_file"])
    LOGGER.info("Output file created: %s", output_path)

    return {
        "matches": filtered_matches,
        "total_found": total_found,
        "matches_written": len(filtered_matches),
        "output_path": str(output_path),
    }


def _finish(exit_code: int) -> int:
    """Log the final process exit code and return it to the caller.

    Args:
        exit_code: Process exit code to return.

    Returns:
        The same process exit code.

    Raises:
        None.
    """
    LOGGER.info("Script finished with exit code %s", exit_code)
    return exit_code


def main() -> int:
    """Run the configured scoreboard monitor and write its report.

    Args:
        None.

    Returns:
        Exit code 0 on success or 1 for API, logging, or report write failures.

    Raises:
        SystemExit: If configuration loading fails with exit code 2.
    """
    config = load_config()
    try:
        _configure_logger(config["log_file"])
    except OSError as error:
        _log_config_error(
            str(_resolve_project_path(config["log_file"])),
            f"Could not open the log file: {error}",
            exit_code=1,
        )
        sys.stderr.write(
            f"Could not open log file '{config['log_file']}'. "
            "Check the folder and file permissions.\n"
        )
        return 1

    try:
        run_result = run_monitor(config)
    except requests.exceptions.Timeout as error:
        LOGGER.error("Scoreboard request timed out: %s", error, exc_info=True)
        LOGGER.warning(
            "The ESPN scoreboard request timed out. Check the connection and try again."
        )
        return _finish(1)
    except requests.exceptions.ConnectionError as error:
        LOGGER.error("Could not connect to ESPN: %s", error, exc_info=True)
        LOGGER.warning(
            "Could not connect to ESPN. Check the internet connection and try again."
        )
        return _finish(1)
    except requests.exceptions.HTTPError as error:
        LOGGER.error("ESPN returned an unsuccessful HTTP status: %s", error, exc_info=True)
        LOGGER.warning(
            "ESPN returned an unsuccessful HTTP status. Please try again later."
        )
        return _finish(1)
    except requests.exceptions.JSONDecodeError as error:
        LOGGER.error("ESPN returned invalid JSON: %s", error, exc_info=True)
        LOGGER.warning("ESPN returned invalid JSON. Please try again later.")
        return _finish(1)
    except requests.exceptions.RequestException as error:
        LOGGER.error("The ESPN request failed: %s", error, exc_info=True)
        LOGGER.warning("Could not retrieve scoreboard data from ESPN. Please try again.")
        return _finish(1)
    except ValueError as error:
        LOGGER.error("ESPN returned an invalid scoreboard response: %s", error)
        LOGGER.warning("ESPN returned a scoreboard response in an unexpected format.")
        return _finish(1)
    except OSError as error:
        LOGGER.error("Could not write report '%s': %s", config["output_file"], error)
        LOGGER.warning(
            "Could not write report '%s'. Check the folder and file permissions.",
            config["output_file"],
        )
        return _finish(1)

    print(
        f"League: {config['league']} | Matches found: {run_result['total_found']} | "
        f"Matches written: {run_result['matches_written']} | "
        f"Output: {run_result['output_path']}"
    )
    return _finish(0)


if __name__ == "__main__":
    sys.exit(main())

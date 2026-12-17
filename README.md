# Football Match Monitor

## Purpose

The Football Match Monitor retrieves fixtures and results from ESPN, filters them by
league, team, and status, and produces a text report and run log. It is intended for a
colleague who needs a repeatable, configurable scoreboard check. The project includes
both a command-line entry point and a local web dashboard with editable settings,
match search, report download, and recent log activity.

## Dependencies

Use Python 3.11 or newer. Runtime and test packages are listed in
`requirements.txt`:

- `requests` for the ESPN HTTP request.
- `pytest` for the offline test suite.

From the project folder, create an isolated environment and install the dependencies:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
```

## Configuration settings

The script reads `config.json` once at startup. `league`, `team_filter`, and
`output_file` are required. The optional settings receive their defaults when they
are omitted.

| Name | Type | Default | What it does | Example value |
|---|---|---|---|---|
| `league` | string | Required | ESPN soccer league code used to build the scoreboard URL. Must not be empty. | `"sco.1"` |
| `team_filter` | string | Required | Case-insensitive substring to find in either team name. An empty string disables team filtering. | `"Celtic"` |
| `output_file` | string | Required | Report filename or path. Relative paths are resolved from the project folder. | `"football_report.txt"` |
| `status_filter` | string | `"all"` | `all` includes every match; `completed` selects matches where ESPN marks `completed` true; `scheduled` selects matches whose ESPN state is `pre`. | `"all"` |
| `log_file` | string | `"automation.log"` | Log filename or path. Relative paths are resolved from the project folder; log entries append across runs. | `"automation.log"` |
| `timeout_seconds` | number | `10` | Positive HTTP request timeout in seconds. | `10` |
| `web_port` | integer | `8765` | Local port used by the dashboard. Must be between 1 and 65535. | `8765` |

Invalid or missing configuration exits with code `2` and a plain-language message. A
configuration error is written to the default `automation.log` because the configured
log file cannot be trusted until the configuration has loaded successfully.

## Inputs

- `config.json` in the project folder. The committed sample selects the Scottish
  Premiership (`sco.1`), filters for Celtic, and writes `football_report.txt`.
- ESPN's soccer scoreboard API, requested at
  `https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/scoreboard`.
  Replace `{league}` with the configured ESPN league code, such as `sco.1` for the
  Scottish Premiership or `eng.1` for the English Premier League.

The script expects the response to contain an `events` list. Match details are read
from each event's first competition, including its status and home/away competitors.

## Outputs

All relative output paths are written under the project folder.

**Text report** — `output_file` is overwritten on every successful run. It contains
the league, generation time, active filters, one block per included match, and counts.
When no matches pass the filters, it includes an explicit message:

```text
Football Match Report
League: sco.1
Generated: 2026-12-17 11:30:00
Filters: team=Celtic, status=all
--------------------------------------------------
Celtic 1 - 0 Dundee
  Status: Full Time
  Kick-off: 2026-08-03 18:30
--------------------------------------------------
Matches found: 3 | Matches written: 1
```

**Run log** — `log_file` is appended to across runs. It records startup settings,
the selected league, retrieved and filtered counts, output path, errors, skipped
events, and the final exit code. Entries use this format:

```text
2026-12-17 11:30:00 | INFO     | League selected: sco.1
2026-12-17 11:30:01 | INFO     | Script finished with exit code 0
```

**Console** — on success, the script prints a short summary:

```text
League: sco.1 | Matches found: 3 | Matches written: 1 | Output: C:\path\to\foot-scores\football_report.txt
```

Warnings and friendly error messages may also appear on the console. Technical error
details are recorded in the log. Exit codes are `0` for success, `1` for API or file
failures, and `2` for configuration errors.

**Web dashboard** — when started with `web_app.py`, the local interface displays
league and match counts, lets you edit monitor settings, runs the scoreboard on
demand, searches returned matches, downloads the text report, and shows recent log
activity. It is served only at `http://127.0.0.1:<web_port>` and does not expose a
public network listener. The league selector shows ESPN soccer competitions whose
codes identify England (`eng.*`) or Scotland (`sco.*`) only when that league's ESPN
teams endpoint returns active teams. The selected team's list comes from that same
verified ESPN response.

**Startup test report** — every dashboard launch runs the complete offline pytest
suite before opening the server. A uniquely named `test_results_*.txt` file is written
under `test_files/` with each test result, pytest output, and exit code. The dashboard
does not start if tests fail or the report cannot be saved.

## How to run it

From a clean checkout, open PowerShell in the project folder and run:

```powershell
py -3.11 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe football_monitor.py
```

Edit `config.json` to change the league, team/status filters, output paths, request
timeout, or dashboard port. The script requires network access to ESPN.

To start the dashboard instead, run:

```powershell
.\.venv\Scripts\python.exe web_app.py
```

Open the printed `http://127.0.0.1:8765` address in a browser. Use **Run scoreboard**
to fetch data. The settings form can save the league, team/status filters, timeout,
report filename, and log filename to `config.json`. The dashboard accepts only plain
filenames for report and log outputs, keeping those files in the project folder. Stop
the server with `Ctrl+C`. Change `web_port` directly in `config.json` and restart the
server to use another port.

## How to run the tests

From the project folder, run:

```powershell
.\.venv\Scripts\python.exe -m pytest
```

The tests use `tests/fixtures/sample_scoreboard.json` and mock `requests.get`; they do
not make live API requests. Test-created files use pytest's temporary directories.
Starting the dashboard runs this same suite and stores a separate test report for
that launch in `test_files/`.

## Known limitations

- ESPN's scoreboard endpoint is undocumented and unofficial. Its availability,
  response fields, or behavior may change without notice.
- The scoreboard endpoint returns a limited date window. An empty report can mean
  that no events are currently returned or that the configured filters excluded
  them; it is not necessarily a fault.
- The team filter is a case-insensitive substring match. A short name can match
  multiple or unintended teams.
- `scheduled` is determined from ESPN's `status.type.state == "pre"` field. It does
  not additionally restrict fixtures to the current calendar day.
- The parser reads the first competition for each event and expects ESPN fields such
  as `competitors[].homeAway` and `team.displayName`. Unexpected or missing fields
  cause that event to be skipped with a warning.
- ISO date strings are formatted without converting their timezone. The timezone
  marker is omitted in the report, so interpret the displayed time using the API's
  source timezone (the observed `Z` values are UTC).
- `Matches found` counts the events returned by the API, while `Matches written`
  counts parsed events that passed the filters. An event skipped for malformed data
  can therefore contribute to the first count but not the second.
- The request is made once per run with no retry or caching. A timeout, connection
  problem, or unsuccessful HTTP status ends the run.
- The dashboard is a local-only, standard-library HTTP server, not a multi-user hosted
  service. It must remain running while the browser is in use, and its port setting
  takes effect after a restart.
- The web settings form limits report and log output to plain ASCII filenames in the
  project folder. The command-line monitor can still use paths in `config.json`.
- League codes and team choices are loaded from ESPN's unofficial discovery endpoints.
  ESPN may change the catalog or team response shape; network access is required to
  verify league teams and populate the dropdowns.
- The UK dropdown is limited to ESPN entries using English (`eng.*`) and Scottish
  (`sco.*`) codes. ESPN's current catalog did not expose Welsh or Northern Irish
  domestic league codes, so those cannot be selected through this dashboard.

"use strict";

const settingsForm = document.querySelector("#settings-form");
const settingsMessage = document.querySelector("#settings-message");
const runButton = document.querySelector("#run-button");
const matchList = document.querySelector("#match-list");
const searchInput = document.querySelector("#match-search");
const leagueSelect = document.querySelector("#league");
const teamSelect = document.querySelector("#team-filter");
const toast = document.querySelector("#toast");
let displayedMatches = [];
let toastTimer;

async function requestJson(url, options = {}) {
  const response = await fetch(url, options);
  const responseData = await response.json();
  if (!response.ok) {
    throw new Error(responseData.error || "The request could not be completed.");
  }
  return responseData;
}

function showToast(message) {
  toast.textContent = message;
  toast.classList.add("visible");
  window.clearTimeout(toastTimer);
  toastTimer = window.setTimeout(() => toast.classList.remove("visible"), 3200);
}

function setSettings(config) {
  settingsForm.elements.status_filter.value = config.status_filter;
  settingsForm.elements.timeout_seconds.value = config.timeout_seconds;
  settingsForm.elements.output_file.value = config.output_file;
  settingsForm.elements.log_file.value = config.log_file;
  updateFilterSummary(config.status_filter);
}

function updateFilterSummary(statusFilter) {
  const teamFilter = teamSelect.value;
  document.querySelector("#filter-summary").textContent =
    `Team: ${teamFilter || "all teams"}  ·  Status: ${statusFilter}`;
}

function findSavedLeagueCode(savedLeague, leagueCatalog) {
  const exactMatch = leagueCatalog.find((league) => league.code === savedLeague);
  if (exactMatch) {
    return exactMatch.code;
  }

  const previousDisplayFormat = savedLeague.match(/\(([a-z0-9._-]+)\)$/i);
  if (!previousDisplayFormat) {
    return "";
  }
  return leagueCatalog.some((league) => league.code === previousDisplayFormat[1])
    ? previousDisplayFormat[1]
    : "";
}

async function loadLeagueOptions(config) {
  leagueSelect.disabled = true;
  teamSelect.disabled = true;
  runButton.disabled = true;
  let leagueCatalog;
  try {
    leagueCatalog = await requestJson("/api/leagues");
    const options = [makeElement("option", "", "Choose a UK league")];
    options[0].value = "";
    for (const league of leagueCatalog.leagues) {
      const option = makeElement(
        "option",
        "",
        `${league.name} (${league.code})`,
      );
      option.value = league.code;
      options.push(option);
    }
    leagueSelect.replaceChildren(...options);
    const savedLeagueCode = findSavedLeagueCode(
      config.league,
      leagueCatalog.leagues,
    );
    leagueSelect.value = savedLeagueCode;
    document.querySelector("#league-hint").textContent =
      `${leagueCatalog.leagues.length} UK leagues with teams listed by ESPN.`;
    if (!savedLeagueCode) {
      teamSelect.replaceChildren(makeElement("option", "", "Choose a league first"));
      document.querySelector("#league-hint").textContent =
        "Your saved league is unavailable. Choose a UK league and save settings.";
      return;
    }
  } catch (error) {
    leagueSelect.replaceChildren(makeElement("option", "", "Could not load leagues"));
    teamSelect.replaceChildren(makeElement("option", "", "Choose a league first"));
    document.querySelector("#league-hint").textContent = error.message;
    showToast(error.message);
    return;
  } finally {
    leagueSelect.disabled = false;
  }

  try {
    const savedLeagueCode = leagueSelect.value;
    const teamCatalog = await loadTeamOptions(
      savedLeagueCode,
      config.team_filter,
    );
    const savedTeam = teamCatalog.teams.includes(config.team_filter)
      ? config.team_filter
      : "";
    if (
      config.league !== savedLeagueCode ||
      config.team_filter !== savedTeam
    ) {
      const correctedConfig = {
        ...config,
        league: savedLeagueCode,
        team_filter: savedTeam,
      };
      const result = await requestJson("/api/config", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(correctedConfig),
      });
      setSettings(result.config);
      teamSelect.value = savedTeam;
      updateFilterSummary(result.config.status_filter);
      showToast("Saved settings updated to an ESPN league and team.");
    }
    runButton.disabled = false;
  } catch (error) {
    teamSelect.replaceChildren(makeElement("option", "", "Could not load teams"));
    showToast(error.message);
  }
}

async function loadTeamOptions(leagueCode, selectedTeam) {
  const saveButton = document.querySelector("#save-settings");
  saveButton.disabled = true;
  teamSelect.disabled = true;
  teamSelect.replaceChildren(makeElement("option", "", "Loading teams…"));
  const teamCatalog = await requestJson(
    `/api/teams?league=${encodeURIComponent(leagueCode)}`,
  );
  const allTeamsOption = makeElement("option", "", "All teams");
  allTeamsOption.value = "";
  const options = [allTeamsOption];
  for (const teamName of teamCatalog.teams) {
    const option = makeElement("option", "", teamName);
    option.value = teamName;
    options.push(option);
  }
  teamSelect.replaceChildren(...options);
  teamSelect.value = selectedTeam || "";
  teamSelect.disabled = false;
  saveButton.disabled = false;
  document.querySelector("#stat-league").textContent = leagueCode;
  document.querySelector("#stat-league-name").textContent = teamCatalog.name;
  updateFilterSummary(settingsForm.elements.status_filter.value);
  return teamCatalog;
}

function makeElement(tagName, className, text) {
  const element = document.createElement(tagName);
  if (className) {
    element.className = className;
  }
  if (text !== undefined) {
    element.textContent = text;
  }
  return element;
}

function renderMatches(matches) {
  displayedMatches = matches;
  const searchTerm = searchInput.value.trim().toLocaleLowerCase();
  const visibleMatches = matches.filter((match) =>
    `${match.home_team} ${match.away_team} ${match.status}`
      .toLocaleLowerCase()
      .includes(searchTerm),
  );
  matchList.replaceChildren();

  if (visibleMatches.length === 0) {
    const emptyState = makeElement("div", "empty-state");
    emptyState.append(
      makeElement("span", "empty-icon", "⚽"),
      makeElement("strong", "", matches.length ? "No matches found" : "No matches matched your filters"),
      makeElement(
        "p",
        "",
        matches.length
          ? "Try another team name in the search box."
          : "The report is still created when the filters return no matches.",
      ),
    );
    matchList.append(emptyState);
    document.querySelector("#match-count").textContent =
      matches.length ? `0 of ${matches.length} matches shown` : "0 matches shown";
    return;
  }

  for (const match of visibleMatches) {
    const row = makeElement("article", "match-row");
    const teams = makeElement("div", "match-teams");
    const pair = makeElement("div", "team-pair");
    pair.append(
      makeElement("span", "", match.home_team),
      makeElement("span", "versus", "vs"),
      makeElement("span", "", match.away_team),
    );
    teams.append(
      pair,
      makeElement("div", "match-time", `Kick-off · ${match.kickoff || "Unknown"}`),
    );

    const hasScores = match.home_score !== null && match.away_score !== null;
    const score = hasScores
      ? `${match.home_score} - ${match.away_score}`
      : "Upcoming";
    const scoreClass = hasScores ? "match-score" : "match-score pending";
    const isCompleted = match.is_completed === true;
    const isScheduled = match.status_state === "pre";
    const statusClass = isCompleted
      ? "status-badge status-completed"
      : isScheduled
        ? "status-badge status-scheduled"
        : "status-badge status-other";

    row.append(
      teams,
      makeElement("div", scoreClass, score),
      makeElement("span", statusClass, match.status || "Status unavailable"),
    );
    matchList.append(row);
  }
  document.querySelector("#match-count").textContent =
    searchTerm
      ? `${visibleMatches.length} of ${matches.length} matches shown`
      : `${matches.length} matches shown`;
}

function setRunSummary(result) {
  document.querySelector("#stat-found").textContent = result.total_found;
  document.querySelector("#stat-written").textContent = result.matches_written;
  document.querySelector("#stat-updated").textContent =
    result.generated_at || "Just now";
  renderMatches(result.matches);
}

function renderActivity(lines) {
  const activityList = document.querySelector("#activity-list");
  activityList.replaceChildren();
  const relevantLines = lines.slice(-8).reverse();

  if (relevantLines.length === 0) {
    activityList.append(
      makeElement("p", "activity-empty", "Activity will appear here after you run the monitor."),
    );
    return;
  }

  for (const line of relevantLines) {
    const item = makeElement("div", "activity-item");
    const match = line.match(/^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \| (\w+)/);
    if (match) {
      item.append(makeElement("time", "", `${match[1]} · ${match[2]}`));
    }
    item.append(document.createTextNode(match ? line.slice(match[0].length).replace(/^\s*\|\s*/, "") : line));
    if (line.includes("| ERROR")) {
      item.classList.add("error");
    } else if (line.includes("| WARNING")) {
      item.classList.add("warning");
    }
    activityList.append(item);
  }
}

async function loadDashboard() {
  try {
    const state = await requestJson("/api/state");
    setSettings(state.config);
    await loadLeagueOptions(state.config);
    if (state.last_run) {
      setRunSummary(state.last_run);
    }
    const logData = await requestJson("/api/log");
    renderActivity(logData.lines);
  } catch (error) {
    showToast(error.message);
  }
}

leagueSelect.addEventListener("change", async () => {
  runButton.disabled = true;
  try {
    await loadTeamOptions(leagueSelect.value, "");
    updateFilterSummary(settingsForm.elements.status_filter.value);
  } catch (error) {
    teamSelect.disabled = true;
    teamSelect.replaceChildren(makeElement("option", "", "Could not load teams"));
    showToast(error.message);
  }
});

teamSelect.addEventListener("change", () =>
  updateFilterSummary(settingsForm.elements.status_filter.value),
);
settingsForm.elements.status_filter.addEventListener("change", () =>
  updateFilterSummary(settingsForm.elements.status_filter.value),
);

settingsForm.addEventListener("submit", async (event) => {
  event.preventDefault();
  settingsMessage.textContent = "Saving…";
  settingsMessage.classList.remove("success");

  const settings = {
    league: leagueSelect.value,
    team_filter: teamSelect.value,
    status_filter: settingsForm.elements.status_filter.value,
    timeout_seconds: Number(settingsForm.elements.timeout_seconds.value),
    output_file: settingsForm.elements.output_file.value.trim(),
    log_file: settingsForm.elements.log_file.value.trim(),
  };

  try {
    const result = await requestJson("/api/config", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(settings),
    });
    setSettings(result.config);
    runButton.disabled = false;
    settingsMessage.textContent = result.message;
    settingsMessage.classList.add("success");
    showToast("Settings saved");
    refreshActivity();
  } catch (error) {
    settingsMessage.textContent = error.message;
  }
});

runButton.addEventListener("click", async () => {
  runButton.disabled = true;
  runButton.classList.add("loading");
  runButton.innerHTML = "<span aria-hidden=\"true\">↻</span> Fetching scoreboard…";
  try {
    const result = await requestJson("/api/run", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: "{}",
    });
    setRunSummary(result);
    showToast(`${result.matches_written} matches added to the report`);
    refreshActivity();
  } catch (error) {
    showToast(error.message);
    refreshActivity();
  } finally {
    runButton.disabled = false;
    runButton.classList.remove("loading");
    runButton.innerHTML = "<span aria-hidden=\"true\">↻</span> Run scoreboard";
  }
});

function refreshActivity() {
  requestJson("/api/log")
    .then((logData) => renderActivity(logData.lines))
    .catch((error) => showToast(error.message));
}

searchInput.addEventListener("input", () => renderMatches(displayedMatches));

loadDashboard();

"""Build readable, analysis-ready CSVs from a Lega Serie A download."""

import argparse
import csv
import gzip
import json
import re
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open(newline="", encoding="utf-8-sig") as source:
        return list(csv.DictReader(source))


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", newline="", encoding="utf-8-sig") as output:
        writer = csv.DictWriter(output, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)


def is_true(value: str | bool | None) -> bool:
    return str(value).casefold() in {"true", "1", "yes"}


def result_for_team(team_score: str, opponent_score: str) -> str:
    if not team_score or not opponent_score:
        return ""
    if int(team_score) > int(opponent_score):
        return "W"
    if int(team_score) < int(opponent_score):
        return "L"
    return "D"


def read_raw_matches(path: Path) -> dict[str, dict]:
    response = json.loads(path.read_text(encoding="utf-8"))
    return {
        match["matchId"]: match
        for match in response.get("matches", [])
        if match.get("matchId")
    }


def read_metric_dictionary(path: Path) -> list[dict[str, str]]:
    metrics = {}
    open_source = gzip.open if path.suffix == ".gz" else open
    with open_source(path, "rt", encoding="utf-8") as source:
        for line in source:
            if not line.strip():
                continue
            match = json.loads(line)
            for scope, response_key in (("team", "teamstats"), ("player", "playerstats")):
                response = match.get(response_key) or {}
                if scope == "team":
                    stats = response.get("stats", [])
                else:
                    stats = [
                        stat
                        for player in response.get("players", [])
                        for stat in player.get("stats", [])
                    ]
                for stat in stats:
                    stat_id = stat.get("statsId")
                    if not stat_id:
                        continue
                    metrics[(scope, stat_id)] = {
                        "scope": scope,
                        "stat_id": stat_id,
                        "stat_label": stat.get("statsLabel", ""),
                        "label_abbreviation": stat.get("statsLabelAbbreviation", ""),
                        "unit": stat.get("statsUnit", ""),
                        "unit_abbreviation": stat.get("statsUnitAbbreviation", ""),
                    }
    return [metrics[key] for key in sorted(metrics)]


def build_matches(
    source_rows: list[dict[str, str]], raw_matches: dict[str, dict], season: str
) -> tuple[list[dict], dict[str, dict]]:
    rows = []
    contexts = {}
    for source in source_rows:
        raw = raw_matches.get(source["match_id"], {})
        matchday_label = (raw.get("matchSet") or {}).get("name", "")
        # Historical labels include an ordinal suffix, for example "1ª Giornata".
        matchday_match = re.search(r"\b(\d+)(?!\d)", matchday_label)
        matchday_number = int(matchday_match.group(1)) if matchday_match else ""
        home = source.get("home_team", "")
        away = source.get("away_team", "")
        home_score = source.get("home_score", "")
        away_score = source.get("away_score", "")
        score = (
            f"{home_score}-{away_score}"
            if home_score != "" and away_score != ""
            else "vs"
        )
        fixture_label = " | ".join(
            part for part in (season, matchday_label, f"{home} {score} {away}".strip()) if part
        )
        row = {
            "fixture_label": fixture_label,
            "competition": "Serie A",
            "season": season,
            "matchday_number": matchday_number,
            "matchday": matchday_label,
            "date_local": source.get("date_local", ""),
            "home_team": home,
            "home_score": home_score,
            "away_team": away,
            "away_score": away_score,
            "status": source.get("status", ""),
            "stadium": source.get("stadium", ""),
            "match_id": source["match_id"],
            "date_utc": source.get("date_utc", ""),
            "home_team_id": source.get("home_team_id", ""),
            "away_team_id": source.get("away_team_id", ""),
        }
        rows.append(row)
        contexts[source["match_id"]] = row
    return rows, contexts


def team_context(match: dict, team_id: str) -> dict:
    is_home = team_id == match["home_team_id"]
    if is_home:
        team, opponent = match["home_team"], match["away_team"]
        team_score, opponent_score = match["home_score"], match["away_score"]
        opponent_id = match["away_team_id"]
    else:
        team, opponent = match["away_team"], match["home_team"]
        team_score, opponent_score = match["away_score"], match["home_score"]
        opponent_id = match["home_team_id"]
    return {
        "fixture_label": match["fixture_label"],
        "competition": match["competition"],
        "season": match["season"],
        "matchday_number": match["matchday_number"],
        "matchday": match["matchday"],
        "date_local": match["date_local"],
        "team": team,
        "opponent": opponent,
        "is_home": is_home,
        "team_score": team_score,
        "opponent_score": opponent_score,
        "result": result_for_team(team_score, opponent_score),
        "match_id": match["match_id"],
        "team_id": team_id,
        "opponent_id": opponent_id,
    }


def build_team_match_stats(
    source_rows: list[dict[str, str]], contexts: dict[str, dict]
) -> tuple[list[dict], list[str]]:
    team_matches = {}
    stat_ids = set()
    for source in source_rows:
        match = contexts[source["match_id"]]
        selected_id = source["team_id"]
        opponent_id = source["opponent_id"]
        selected = team_context(match, selected_id)
        opponent = team_context(match, opponent_id)
        if selected["is_home"] != is_true(source.get("is_home")):
            raise ValueError(f"Home/away mismatch for match {source['match_id']}")
        selected_key = (source["match_id"], selected_id)
        opponent_key = (source["match_id"], opponent_id)
        team_matches.setdefault(selected_key, selected)
        team_matches.setdefault(opponent_key, opponent)
        stat_id = source.get("stat_id", "")
        if stat_id:
            stat_ids.add(stat_id)
            team_matches[selected_key][stat_id] = source.get("value", "")
            team_matches[opponent_key][stat_id] = source.get("opponent_value", "")

    fields = [
        "fixture_label", "competition", "season", "matchday_number", "matchday",
        "date_local", "team", "opponent", "is_home", "team_score", "opponent_score",
        "result", *sorted(stat_ids), "match_id", "team_id", "opponent_id",
    ]
    return list(team_matches.values()), fields


def build_player_match_stats(
    source_rows: list[dict[str, str]], contexts: dict[str, dict]
) -> tuple[list[dict], list[str]]:
    base_fields = {
        "match_id", "date_local", "round", "team_id", "team", "player_id",
        "provider_player_id", "player", "shirt_name", "shirt_number", "position",
    }
    stat_ids = sorted({key for row in source_rows for key in row if key not in base_fields})
    rows = []
    for source in source_rows:
        match = contexts[source["match_id"]]
        row = team_context(match, source["team_id"])
        row.update(
            {
                "player_name": source.get("shirt_name") or source.get("player", ""),
                "shirt_number": source.get("shirt_number", ""),
                "position": source.get("position", ""),
                "player_id": source.get("player_id", ""),
            }
        )
        row.update({stat_id: source.get(stat_id, "") for stat_id in stat_ids})
        rows.append(row)
    fields = [
        "fixture_label", "competition", "season", "matchday_number", "matchday",
        "date_local", "team", "opponent", "is_home", "team_score", "opponent_score",
        "result", "player_name", "shirt_number", "position", *stat_ids,
        "match_id", "team_id", "opponent_id", "player_id",
    ]
    return rows, fields


def build_season_players(
    roster_rows: list[dict[str, str]],
    player_rows: list[dict[str, str]],
) -> list[dict]:
    players = {}
    for source in roster_rows:
        player_id = source.get("player_id", "")
        if not player_id:
            continue
        players[player_id] = {
            "player_name": source.get("shirt_name") or source.get("name", ""),
            "shirt_number": source.get("shirt_number", ""),
            "position": source.get("position", ""),
            "date_of_birth": source.get("date_of_birth", ""),
            "nationality": source.get("nationality", ""),
            "in_season_roster": True,
            "matches_with_stats": set(),
            "player_id": player_id,
        }
    for source in player_rows:
        player_id = source.get("player_id", "")
        if not player_id:
            continue
        player = players.setdefault(
            player_id,
            {
                "player_name": source.get("shirt_name") or source.get("player", ""),
                "shirt_number": source.get("shirt_number", ""),
                "position": source.get("position", ""),
                "date_of_birth": "",
                "nationality": "",
                "in_season_roster": False,
                "matches_with_stats": set(),
                "player_id": player_id,
            },
        )
        player["matches_with_stats"].add(source.get("match_id", ""))

    rows = [
        {
            "player_name": player["player_name"],
            "shirt_number": player["shirt_number"],
            "position": player["position"],
            "date_of_birth": player["date_of_birth"],
            "nationality": player["nationality"],
            "in_season_roster": player["in_season_roster"],
            "matches_with_stats": len(player["matches_with_stats"]),
            "player_id": player["player_id"],
        }
        for player in players.values()
    ]
    return sorted(rows, key=lambda row: row["player_name"].casefold())


def build_season_player_teams(
    roster_rows: list[dict[str, str]], player_rows: list[dict[str, str]]
) -> list[dict[str, object]]:
    memberships = {}
    for source in roster_rows:
        player_id = source.get("player_id", "")
        team_id = source.get("team_id", "")
        if not player_id or not team_id:
            continue
        memberships[(player_id, team_id)] = {
            "player_name": source.get("shirt_name") or source.get("name", ""),
            "team": source.get("team", ""),
            "in_season_roster": True,
            "matches_with_stats": set(),
            "player_id": player_id,
            "team_id": team_id,
        }
    for source in player_rows:
        player_id = source.get("player_id", "")
        team_id = source.get("team_id", "")
        if not player_id or not team_id:
            continue
        membership = memberships.setdefault(
            (player_id, team_id),
            {
                "player_name": source.get("shirt_name") or source.get("player", ""),
                "team": source.get("team", ""),
                "in_season_roster": False,
                "matches_with_stats": set(),
                "player_id": player_id,
                "team_id": team_id,
            },
        )
        membership["matches_with_stats"].add(source.get("match_id", ""))
    rows = [
        {
            **{key: value for key, value in membership.items() if key != "matches_with_stats"},
            "matches_with_stats": len(membership["matches_with_stats"]),
        }
        for membership in memberships.values()
    ]
    return sorted(rows, key=lambda row: (str(row["team"]).casefold(), str(row["player_name"]).casefold()))


def write_dataset_readme(path: Path, summary: dict, metrics: list[dict[str, str]]) -> None:
    lines = [
        "SERIE A DATASET README",
        "======================",
        "",
        f"Competition: Serie A",
        f"Season: {summary['season']}",
        f"Matches: {summary['match_count']}",
        f"Team-match rows: {summary['team_match_count']}",
        f"Player-match rows: {summary['player_match_row_count']}",
        f"Unique players: {summary['season_player_count']}",
        f"Player-team rows: {summary['season_player_team_count']}",
        "",
        "HOW TO READ THE FILES",
        "---------------------",
        "matches_cleaned.csv: one row per match.",
        "team_match_stats_cleaned.csv: one row per team in a match.",
        "player_match_stats_cleaned.csv: one row per player-stat entry in a match.",
        "season_players_cleaned.csv: one row per player ID in the season data.",
        "season_player_teams_cleaned.csv: one row per player ID and team ID.",
        "metric_dictionary_cleaned.csv: source labels and units for stat-ID columns.",
        "clean_manifest.json: collection and cleaning counts and completeness details.",
        "",
        "JOIN KEYS",
        "---------",
        "match_id connects match, team-match, and player-match rows.",
        "team_id identifies the team in team-match and player-team records.",
        "player_id connects player-match, season-player, and player-team records.",
        "fixture_label is for reading and filtering; use match_id for joins.",
        "",
        "FIXED COLUMNS",
        "-------------",
        "matches_cleaned.csv:",
        "  fixture_label: readable season, matchday, teams, and score; text.",
        "  competition, season, matchday: competition and season labels; text.",
        "  matchday_number: numeric league matchday; integer.",
        "  date_local: local kickoff timestamp as supplied; timestamp text.",
        "  date_utc: kickoff timestamp in UTC; ISO timestamp text ending in Z.",
        "  home_team, away_team: team display names; text.",
        "  home_score, away_score: goals scored; integer when available.",
        "  status: source match status; text.",
        "  stadium: stadium display name; text.",
        "  match_id, home_team_id, away_team_id: stable source identifiers; text.",
        "",
        "team_match_stats_cleaned.csv:",
        "  fixture and competition fields: same meaning as in matches_cleaned.csv.",
        "  team, opponent: team display names; text.",
        "  is_home: whether this row's team was at home; boolean.",
        "  team_score, opponent_score: goals from this team's perspective; integer.",
        "  result: W, D, or L from this team's perspective; text.",
        "  remaining statistic columns: see METRIC VARIABLES below.",
        "  match_id, team_id, opponent_id: stable source identifiers; text.",
        "",
        "player_match_stats_cleaned.csv:",
        "  fixture/team context fields: same meaning as in team_match_stats_cleaned.csv.",
        "  player_name: player display name; text.",
        "  shirt_number: squad number; text because values may be absent or nonnumeric.",
        "  position: source position label; text.",
        "  remaining statistic columns: see METRIC VARIABLES below.",
        "  match_id, team_id, opponent_id, player_id: stable source identifiers; text.",
        "",
        "season_players_cleaned.csv:",
        "  player_name, position, nationality: source player attributes; text.",
        "  shirt_number: squad number; text.",
        "  date_of_birth: source birth date; date text when available.",
        "  in_season_roster: whether the season-roster response lists the player; boolean.",
        "  matches_with_stats: distinct matches with a player-stat row; integer.",
        "  player_id: stable source identifier; text.",
        "",
        "season_player_teams_cleaned.csv:",
        "  player_name, team: display names; text.",
        "  in_season_roster: whether that player's team roster lists them; boolean.",
        "  matches_with_stats: distinct matches with a player-stat row for that team; integer.",
        "  player_id, team_id: stable source identifiers; text.",
        "",
        "metric_dictionary_cleaned.csv:",
        "  scope: player or team statistic; text.",
        "  stat_id: source metric identifier and corresponding wide-table column; text.",
        "  stat_label: label supplied by the source; text.",
        "  label_abbreviation: source abbreviation, if supplied; text.",
        "  unit: source unit, if supplied; text.",
        "  unit_abbreviation: source unit abbreviation, if supplied; text.",
        "",
        "INTERPRETATION NOTES",
        "--------------------",
        "Metric labels and units are copied from the Lega API. A label may be",
        "technical, untranslated, or identical to its stat_id; this file does not",
        "invent a definition. A unit shown as [not supplied] was blank in the API.",
        "Percent-looking metric names are not proof of a percentage unit; consult",
        "the dictionary and validate before interpreting or comparing them.",
        "",
        "An empty CSV cell means the source did not provide a value. Numeric zero",
        "is a source-provided zero and should not be changed to blank. A missing",
        "player-match row does not prove zero minutes or non-selection.",
        "matches_with_stats counts rows/matches with returned stats, not minutes",
        "played or confirmed appearances. Loan data is stored separately.",
        "",
        "METRIC VARIABLES",
        "-----------------",
        "Each stat_id below is a column in the corresponding team or player table.",
        "Labels and units are source-provided, not independently verified definitions.",
        "",
    ]
    for metric in metrics:
        label = (metric.get("stat_label") or "").strip() or "[not supplied]"
        unit = (metric.get("unit") or "").strip() or "[not supplied]"
        abbreviation = (metric.get("unit_abbreviation") or "").strip()
        unit_text = f"{unit} ({abbreviation})" if abbreviation else unit
        lines.append(
            f"{metric['scope']} | {metric['stat_id']} | {label} | unit: {unit_text}"
        )
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--input-dir",
        default="data/raw/lega_serie_a/2025-2026/milan",
        help="Directory containing the original downloaded CSVs and raw responses",
    )
    parser.add_argument(
        "--output-dir",
        default="data/processed/lega_serie_a/2025-2026/milan",
        help="Directory for the new cleaned CSVs",
    )
    args = parser.parse_args()
    input_dir, output_dir = Path(args.input_dir), Path(args.output_dir)
    required = [
        "matches.csv", "team_match_stats.csv", "player_match_stats.csv",
        "season_roster.csv", "manifest.json", "raw/season_matches.json",
    ]
    missing = [name for name in required if not (input_dir / name).is_file()]
    metric_paths = [
        input_dir / "raw" / "match_stats.jsonl",
        input_dir / "raw" / "match_stats.jsonl.gz",
    ]
    metric_path = next((path for path in metric_paths if path.is_file()), None)
    if metric_path is None:
        missing.append("raw/match_stats.jsonl[.gz]")
    if missing:
        parser.error(f"Missing input files in {input_dir}: {', '.join(missing)}")

    manifest = json.loads((input_dir / "manifest.json").read_text(encoding="utf-8"))
    season = manifest["season"]
    source_matches = read_csv(input_dir / "matches.csv")
    source_team_stats = read_csv(input_dir / "team_match_stats.csv")
    source_player_stats = read_csv(input_dir / "player_match_stats.csv")
    source_roster = read_csv(input_dir / "season_roster.csv")
    for row in source_roster:
        row["team_id"] = row.get("team_id") or manifest.get("team_id", "")
        row["team"] = row.get("team") or manifest.get("team", "")
    raw_matches = read_raw_matches(input_dir / "raw" / "season_matches.json")
    matches, contexts = build_matches(source_matches, raw_matches, season)
    team_stats, team_fields = build_team_match_stats(source_team_stats, contexts)
    player_stats, player_fields = build_player_match_stats(source_player_stats, contexts)
    season_players = build_season_players(source_roster, source_player_stats)
    season_player_teams = build_season_player_teams(source_roster, source_player_stats)
    metric_dictionary = read_metric_dictionary(metric_path)

    if len(matches) != len(source_matches):
        raise ValueError("Cleaned match count does not match the source")
    if len(player_stats) != len(source_player_stats):
        raise ValueError("Cleaned player-match row count does not match the source")
    if len({row["match_id"] for row in matches}) != len(matches):
        raise ValueError("Source matches contain duplicate match IDs")
    missing_matchdays = sum(not row["matchday_number"] for row in matches)

    write_csv(
        output_dir / "matches_cleaned.csv", matches,
        [
            "fixture_label", "competition", "season", "matchday_number", "matchday",
            "date_local", "home_team", "home_score", "away_team", "away_score",
            "status", "stadium", "match_id", "date_utc", "home_team_id", "away_team_id",
        ],
    )
    write_csv(output_dir / "team_match_stats_cleaned.csv", team_stats, team_fields)
    write_csv(
        output_dir / "player_match_stats_cleaned.csv", player_stats, player_fields
    )
    write_csv(
        output_dir / "season_players_cleaned.csv", season_players,
        [
            "player_name", "shirt_number", "position", "date_of_birth", "nationality",
            "in_season_roster", "matches_with_stats", "player_id",
        ],
    )
    write_csv(
        output_dir / "season_player_teams_cleaned.csv",
        season_player_teams,
        [
            "player_name", "team", "in_season_roster", "matches_with_stats",
            "player_id", "team_id",
        ],
    )
    write_csv(
        output_dir / "metric_dictionary_cleaned.csv", metric_dictionary,
        [
            "scope", "stat_id", "stat_label", "label_abbreviation", "unit",
            "unit_abbreviation",
        ],
    )
    summary = {
        "source_directory": str(input_dir),
        "season": season,
        "match_count": len(matches),
        "team_match_count": len(team_stats),
        "player_match_row_count": len(player_stats),
        "season_player_count": len(season_players),
        "season_player_team_count": len(season_player_teams),
        "metric_count": len(metric_dictionary),
        "matchdays_missing": missing_matchdays,
        "players_in_match_data_not_in_roster": sum(
            not player["in_season_roster"] and player["matches_with_stats"] > 0
            for player in season_players
        ),
        "minutes_played_derived": False,
        "loan_data_joined": False,
    }
    (output_dir / "clean_manifest.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    write_dataset_readme(output_dir / "dataset_variables.txt", summary, metric_dictionary)
    print(f"Saved cleaned files to {output_dir}")
    print(
        f"Matches: {len(matches)}; team-match rows: {len(team_stats)}; "
        f"player-match rows: {len(player_stats)}; season players: {len(season_players)}"
    )
    print(f"Missing matchday numbers: {missing_matchdays}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

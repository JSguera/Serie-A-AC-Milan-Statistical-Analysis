"""Download Lega Serie A season data for every club in one pass per match."""

import argparse
import csv
import gzip
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from download_lega_serie_a import (
    COMPETITION_ID,
    LegaClient,
    build_team_stat_rows,
    match_row,
    player_match_rows,
    roster_row,
    write_csv,
    write_json,
)


def matchday_number(match: dict) -> int | None:
    match_set = match.get("matchSet") or {}
    match_name = match_set.get("name", "")
    match_number = re.search(r"\b(\d+)\b", match_name)
    return int(match_number.group(1)) if match_number else None


def metric_row(scope: str, stat: dict) -> dict[str, str]:
    return {
        "scope": scope,
        "stat_id": stat.get("statsId", ""),
        "stat_label": stat.get("statsLabel", ""),
        "label_abbreviation": stat.get("statsLabelAbbreviation", ""),
        "unit": stat.get("statsUnit", ""),
        "unit_abbreviation": stat.get("statsUnitAbbreviation", ""),
    }


def collect_metric_rows(metrics: dict, scope: str, stats: list[dict]) -> None:
    for stat in stats:
        stat_id = stat.get("statsId")
        if stat_id:
            metrics[(scope, stat_id)] = metric_row(scope, stat)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", default="2025/2026", help="Season name, e.g. 2025/2026")
    parser.add_argument(
        "--delay", type=float, default=0.5, help="Seconds between API requests"
    )
    parser.add_argument(
        "--output-dir",
        help="Output directory (defaults to data/raw/lega_serie_a/<season>/league)",
    )
    parser.add_argument(
        "--matchday", type=int, help="Optional matchday filter for a small pilot run"
    )
    args = parser.parse_args()
    if args.delay < 0:
        parser.error("--delay must be zero or greater")
    if args.matchday is not None and args.matchday < 1:
        parser.error("--matchday must be a positive integer")

    output_dir = Path(args.output_dir) if args.output_dir else (
        Path("data/raw/lega_serie_a") / args.season.replace("/", "-") / "league"
    )
    raw_dir = output_dir / "raw"
    client = LegaClient(args.delay)
    seasons_response = client.get(
        f"competitions/{quote(COMPETITION_ID, safe='')}/seasons"
    )
    season = next(
        (
            item
            for item in seasons_response.get("seasons", [])
            if item.get("seasonName", "").casefold() == args.season.casefold()
        ),
        None,
    )
    if season is None:
        available = [item.get("seasonName") for item in seasons_response.get("seasons", [])]
        raise RuntimeError(f"Season {args.season!r} not found. Available: {available}")

    season_id = season["seasonId"]
    season_path_id = quote(season_id, safe="")
    match_response = client.get(f"seasons/{season_path_id}/matches")
    roster_response = client.get(f"teams/{season_path_id}/rosters")
    rosters = roster_response.get("rosters", [])
    teams = {
        (item.get("team") or {}).get("teamId"): item.get("team") or {}
        for item in rosters
        if (item.get("team") or {}).get("teamId")
    }
    fixtures = match_response.get("matches", [])
    if args.matchday is not None:
        fixtures = [
            match for match in fixtures if matchday_number(match) == args.matchday
        ]
    finished_fixtures = [
        match for match in fixtures if match.get("status") == "FINISHED"
    ]
    if not finished_fixtures:
        raise RuntimeError("No finished fixtures matched the selected season and filters")

    write_json(raw_dir / "season_matches.json", match_response)
    write_json(raw_dir / "season_rosters.json", roster_response)
    match_rows = [match_row(match) for match in fixtures]
    roster_rows = []
    for roster in rosters:
        team = roster.get("team") or {}
        for player in roster.get("players", []):
            row = roster_row(player)
            row["team_id"] = team.get("teamId", "")
            row["team"] = team.get("officialName") or team.get("shortName", "")
            roster_rows.append(row)

    team_stat_rows = []
    player_stat_rows = []
    failed_team_stats = []
    failed_player_stats = []
    metrics = {}
    raw_match_path = raw_dir / "match_stats.jsonl.gz"
    with gzip.open(raw_match_path, "wt", encoding="utf-8") as raw_output:
        for index, match in enumerate(finished_fixtures, start=1):
            match_id = match["matchId"]
            match_path_id = quote(match_id, safe="")
            home = match.get("home") or {}
            away = match.get("away") or {}
            team_ids = [home.get("teamId"), away.get("teamId")]
            raw_match = {"match": match}
            try:
                team_response = client.get(
                    f"seasons/{season_path_id}/match/{match_path_id}/teamstats"
                )
                raw_match["teamstats"] = team_response
                collect_metric_rows(metrics, "team", team_response.get("stats", []))
                for team_id in team_ids:
                    if team_id:
                        team_stat_rows.extend(
                            build_team_stat_rows(team_response, match, team_id)
                        )
                if not team_response.get("stats"):
                    failed_team_stats.append(
                        {"match_id": match_id, "error": "Empty team stats response"}
                    )
            except Exception as error:
                failed_team_stats.append({"match_id": match_id, "error": str(error)})

            try:
                player_response = client.get(
                    f"seasons/{season_path_id}/match/{match_path_id}/playerstats"
                )
                raw_match["playerstats"] = player_response
                for entry in player_response.get("players", []):
                    collect_metric_rows(metrics, "player", entry.get("stats", []))
                for team_id in team_ids:
                    if team_id:
                        player_stat_rows.extend(
                            player_match_rows(player_response, match, team_id)
                        )
                if not player_response.get("players"):
                    failed_player_stats.append(
                        {"match_id": match_id, "error": "Empty player stats response"}
                    )
            except Exception as error:
                failed_player_stats.append({"match_id": match_id, "error": str(error)})

            raw_output.write(json.dumps(raw_match, ensure_ascii=False) + "\n")
            row = match_row(match)
            print(
                f"[{index}/{len(finished_fixtures)}] "
                f"{row['home_team']} - {row['away_team']}"
            )

    write_csv(
        output_dir / "matches.csv",
        match_rows,
        [
            "match_id", "date_local", "date_utc", "round", "status",
            "home_team_id", "home_team", "home_score", "away_team_id",
            "away_team", "away_score", "stadium",
        ],
    )
    write_csv(
        output_dir / "team_match_stats.csv",
        team_stat_rows,
        [
            "match_id", "date_local", "round", "team_id", "team",
            "opponent_id", "opponent", "is_home", "stat_id", "stat_label",
            "value", "opponent_value",
        ],
    )
    write_csv(
        output_dir / "player_match_stats.csv",
        player_stat_rows,
        [
            "match_id", "date_local", "round", "team_id", "team", "player_id",
            "provider_player_id", "player", "shirt_name", "shirt_number", "position",
        ],
    )
    write_csv(
        output_dir / "season_roster.csv",
        roster_rows,
        [
            "team_id", "team", "player_id", "provider_player_id", "name",
            "shirt_name", "first_name", "last_name", "shirt_number", "position",
            "player_status", "date_of_birth", "nationality",
        ],
    )
    write_csv(
        output_dir / "metric_dictionary.csv",
        [metrics[key] for key in sorted(metrics)],
        [
            "scope", "stat_id", "stat_label", "label_abbreviation", "unit",
            "unit_abbreviation",
        ],
    )

    finished_count = sum(match.get("status") == "FINISHED" for match in fixtures)
    manifest = {
        "source": "Lega Serie A statistics API",
        "season": args.season,
        "season_id": season_id,
        "downloaded_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "league",
        "team_count": len(teams),
        "team_names": sorted(
            team.get("officialName") or team.get("shortName", "")
            for team in teams.values()
        ),
        "matchday_filter": args.matchday,
        "fixture_count": len(fixtures),
        "finished_fixture_count": finished_count,
        "expected_finished_fixture_count": (
            380 if args.season == "2025/2026" and args.matchday is None else None
        ),
        "fixture_count_complete": (
            finished_count == 380
            if args.season == "2025/2026" and args.matchday is None
            else None
        ),
        "roster_entry_count": len(roster_rows),
        "roster_unique_player_count": len(
            {row["player_id"] for row in roster_rows if row["player_id"]}
        ),
        "team_stats_match_count": finished_count - len(failed_team_stats),
        "player_stats_match_count": finished_count - len(failed_player_stats),
        "team_stat_row_count": len(team_stat_rows),
        "player_match_row_count": len(player_stat_rows),
        "metric_count": len(metrics),
        "team_stats_complete": not failed_team_stats,
        "player_stats_complete": not failed_player_stats,
        "failed_team_stats": failed_team_stats,
        "failed_player_stats": failed_player_stats,
        "raw_match_responses": str(raw_match_path),
    }
    write_json(output_dir / "manifest.json", manifest)
    print(f"\nSaved league data to {output_dir}")
    print(
        f"Teams: {manifest['team_count']}; fixtures: {len(fixtures)}; "
        f"finished: {finished_count}; player rows: {len(player_stat_rows)}"
    )
    if failed_team_stats or failed_player_stats or manifest["fixture_count_complete"] is False:
        print("Download is incomplete; see manifest.json before using the data.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
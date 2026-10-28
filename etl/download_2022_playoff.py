"""Collect the saved 2022/2023 relegation playoff separately, without cleaning."""

import json
from datetime import datetime, timezone
from urllib.parse import quote

import etl.collect_2024_league as collection
from download_lega_serie_a import build_team_stat_rows, match_row, player_match_rows, write_csv, write_json
from download_lega_serie_a_league import collect_metric_rows


def main():
    root = collection.ROOT / "data/raw/lega_serie_a/2022-2023"
    fixture = json.loads((root / "league/raw/excluded_playoff_fixtures.json").read_text(encoding="utf-8"))["matches"]
    assert len(fixture) == 1
    match = fixture[0]
    assert match["status"] == "FINISHED" and match["matchSet"]["roundId"] == 2
    folder = root / "playoff"
    collection.RAW = folder
    client = collection.CachedClient(5)
    prefix = f"seasons/{quote(match['seasonId'], safe='')}/match/{quote(match['matchId'], safe='')}"
    team_response = client.get(prefix + "/teamstats")
    player_response = client.get(prefix + "/playerstats")
    team_ids = {match[side]["teamId"] for side in ("home", "away")}
    teams, players, metrics = [], [], {}
    for team_id in sorted(team_ids):
        teams.extend(build_team_stat_rows(team_response, match, team_id))
        players.extend(player_match_rows(player_response, match, team_id))
    assert {r["team_id"] for r in teams} == team_ids
    assert {r["team_id"] for r in players} == team_ids
    assert len({(r["team_id"], r["player_id"]) for r in players}) == len(players)
    assert all(r["match_id"] == match["matchId"] for r in teams + players)
    collect_metric_rows(metrics, "team", team_response["stats"])
    for player in player_response["players"]:
        collect_metric_rows(metrics, "player", player.get("stats", []))
    write_json(folder / "raw/fixture.json", {"matches": fixture})
    write_json(folder / "raw/teamstats.json", team_response)
    write_json(folder / "raw/playerstats.json", player_response)
    row = match_row(match)
    write_csv(folder / "matches.csv", [row], list(row))
    write_csv(folder / "team_match_stats.csv", teams, ["match_id", "team_id", "team", "opponent_id", "opponent", "is_home", "stat_id", "stat_label", "value", "opponent_value"])
    write_csv(folder / "player_match_stats.csv", players, ["match_id", "team_id", "team", "player_id", "player", "shirt_name", "shirt_number", "position"])
    write_csv(folder / "metric_dictionary.csv", [metrics[k] for k in sorted(metrics)], ["scope", "stat_id", "stat_label", "label_abbreviation", "unit", "unit_abbreviation"])
    write_json(folder / "manifest.json", {
        "source": "Lega Serie A statistics API", "season": "2022/2023",
        "scope": "relegation playoff; excluded from regular-season standings",
        "match_count": 1, "team_count": 2, "match_id": match["matchId"],
        "team_stat_row_count": len(teams), "player_match_row_count": len(players),
        "metric_count": len(metrics), "minimum_request_spacing_seconds": 5,
        "saved_utc": datetime.now(timezone.utc).isoformat(), "cleaning_run": False,
    })
    print(f"Saved playoff: {row['home_team']} {row['home_score']}-{row['away_score']} {row['away_team']}")
    print(f"{len(players)} player-match rows; {len(teams)} team-stat rows; {len(metrics)} metric definitions.")
    print(f"Output: {folder}. Cleaning not run.")


if __name__ == "__main__":
    main()

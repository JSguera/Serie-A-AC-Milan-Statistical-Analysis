"""Extract Milan's 2023/2024 cleaned CSVs from saved league CSVs, offline."""

import argparse
import csv
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FOLDER = ROOT / "data/processed/lega_serie_a/2023-2024"


def read(name):
    with (FOLDER / "league" / name).open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames, list(reader)


def main():
    global FOLDER
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--season', default='2023-2024', choices=['2021-2022', '2022-2023', '2023-2024'])
    args = parser.parse_args()
    FOLDER = ROOT / 'data/processed/lega_serie_a' / args.season
    match_fields, league_matches = read("matches_cleaned.csv")
    team_ids = {r[side + "_team_id"] for r in league_matches
                for side in ("home", "away") if r[side + "_team"] == "Milan"}
    assert len(team_ids) == 1
    team_id = team_ids.pop()
    matches = [r for r in league_matches if team_id in (r["home_team_id"], r["away_team_id"])]
    match_ids = {r["match_id"] for r in matches}
    assert len(matches) == len(match_ids) == 38
    assert {int(r["matchday_number"]) for r in matches} == set(range(1, 39))
    assert sum(r["home_team_id"] == team_id for r in matches) == 19
    outputs = {"matches_cleaned.csv": (match_fields, matches)}

    fields, source = read("player_match_stats_cleaned.csv")
    players = [r for r in source if r["team_id"] == team_id]
    assert {r["match_id"] for r in players} == match_ids
    assert len({(r["match_id"], r["player_id"]) for r in players}) == len(players)
    counts = Counter(r["player_id"] for r in players)
    outputs["player_match_stats_cleaned.csv"] = fields, players

    fields, source = read("team_match_stats_cleaned.csv")
    teams = [r for r in source if r["match_id"] in match_ids]
    # Retain both sides so each Milan fixture supports opponent comparisons.
    assert len(teams) == 76 and set(Counter(r["match_id"] for r in teams).values()) == {2}
    assert sum(r["team_id"] == team_id for r in teams) == 38
    outputs["team_match_stats_cleaned.csv"] = fields, teams

    fields, source = read("season_player_teams_cleaned.csv")
    memberships = [r for r in source if r["team_id"] == team_id]
    assert all(int(r["matches_with_stats"]) == counts[r["player_id"]] for r in memberships)
    member_ids = {r["player_id"] for r in memberships}
    assert set(counts) <= member_ids
    assert len(member_ids) == len(memberships)
    outputs["season_player_teams_cleaned.csv"] = fields, memberships

    fields, source = read("season_players_cleaned.csv")
    membership_lookup = {r["player_id"]: r for r in memberships}
    season_players = []
    for original in source:
        player_id = original["player_id"]
        if player_id in member_ids:
            row = original.copy()
            # League totals may include appearances and roster membership at another club.
            row["matches_with_stats"] = str(counts[player_id])
            row["in_season_roster"] = membership_lookup[player_id]["in_season_roster"]
            season_players.append(row)
    assert len(season_players) == len(member_ids)
    assert sum(int(r["matches_with_stats"]) for r in season_players) == len(players)
    outputs["season_players_cleaned.csv"] = fields, season_players
    outputs["metric_dictionary_cleaned.csv"] = read("metric_dictionary_cleaned.csv")

    destination = FOLDER / "milan"
    assert not any((destination / name).exists() for name in outputs), "Inspect existing exports before replacing them."
    destination.mkdir(parents=True, exist_ok=True)
    for name, (fields, rows) in outputs.items():
        path = destination / name
        with path.open("w", encoding="utf-8-sig", newline="") as handle:
            writer = csv.DictWriter(handle, fieldnames=fields)
            writer.writeheader()
            writer.writerows(rows)
        with path.open(encoding="utf-8-sig", newline="") as handle:
            saved = csv.DictReader(handle)
            assert saved.fieldnames == fields and list(saved) == rows
        print(f"{name}: {len(rows)} rows, {len(fields)} columns; saved values verified")
    print(f"Validated 38 fixtures, 19 home/19 away, {len(players)} Milan player rows, {len(member_ids)} season players.")


if __name__ == "__main__":
    main()

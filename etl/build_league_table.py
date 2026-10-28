"""Build league standings from a complete season of saved match results."""

import argparse
import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
COLUMNS = ["Position", "Team", "Matches Played", "Wins", "Draws", "Losses",
           "Goals For", "Goals Against", "Goal Difference", "Points"]


def build(season):
    folder = ROOT / "data/processed/lega_serie_a" / season / "league"
    with (folder / "matches_cleaned.csv").open(encoding="utf-8-sig", newline="") as handle:
        matches = list(csv.DictReader(handle))
    assert len(matches) == len({m["match_id"] for m in matches}) == 380
    assert all(m["status"] == "FINISHED" and m["season"] == season.replace("-", "/") for m in matches)
    pairs = {(m["home_team"], m["away_team"]) for m in matches}
    assert len(pairs) == 380
    teams = {}
    for match in matches:
        home, away = match["home_team"], match["away_team"]
        hg, ag = int(match["home_score"]), int(match["away_score"])
        assert hg >= 0 and ag >= 0 and home != away
        for team, scored, conceded in [(home, hg, ag), (away, ag, hg)]:
            if team not in teams:
                teams[team] = dict.fromkeys(COLUMNS[2:], 0)
                teams[team]["Team"] = team
            row = teams[team]
            row["Matches Played"] += 1
            row["Wins"] += scored > conceded
            row["Draws"] += scored == conceded
            row["Losses"] += scored < conceded
            row["Goals For"] += scored
            row["Goals Against"] += conceded
    assert len(teams) == 20
    # FIGC's final 2022/23 sanction changes points, not match results.
    adjustments = {"Juventus": -10} if season == "2022-2023" else {}
    groups = defaultdict(list)
    for team, row in teams.items():
        assert row["Matches Played"] == row["Wins"] + row["Draws"] + row["Losses"] == 38
        assert all((team, other) in pairs and (other, team) in pairs for other in teams if other != team)
        row["Goal Difference"] = row["Goals For"] - row["Goals Against"]
        row["Points"] = 3 * row["Wins"] + row["Draws"] + adjustments.get(team, 0)
        groups[row["Points"]].append(team)

    ordered = []
    for points in sorted(groups, reverse=True):
        tied = groups[points]
        # A mini-table uses only matches between clubs tied on season points.
        head_points = dict.fromkeys(tied, 0)
        head_difference = dict.fromkeys(tied, 0)
        for match in matches:
            home, away = match["home_team"], match["away_team"]
            if home in head_points and away in head_points:
                hg, ag = int(match["home_score"]), int(match["away_score"])
                head_points[home] += 3 if hg > ag else 1 if hg == ag else 0
                head_points[away] += 3 if ag > hg else 1 if hg == ag else 0
                head_difference[home] += hg - ag
                head_difference[away] += ag - hg
        def tie_key(team):
            return (head_points[team], head_difference[team],
                    teams[team]["Goal Difference"], teams[team]["Goals For"])
        assert len({tie_key(team) for team in tied}) == len(tied), "Unresolved tie needs review."
        ordered.extend(teams[team] for team in sorted(tied, key=tie_key, reverse=True))
        if len(tied) > 1:
            print(season, "equal points:", ", ".join(sorted(tied, key=tie_key, reverse=True)))

    assert sum(r["Goals For"] for r in ordered) == sum(r["Goals Against"] for r in ordered)
    assert sum(r["Wins"] for r in ordered) == sum(r["Losses"] for r in ordered)
    draws = sum(int(m["home_score"]) == int(m["away_score"]) for m in matches)
    assert sum(r["Points"] for r in ordered) == 3 * 380 - draws + sum(adjustments.values())
    notes = ["Standings calculated from 380 regular-season fixtures; 38 matches per club.",
             "Points: 3 per win and 1 per draw, with any adjustment documented below.",
             "Equal points: head-to-head points, head-to-head goal difference, overall goal difference, goals scored."]
    if season == "2022-2023":
        playoff_path = ROOT / "data/raw/lega_serie_a/2022-2023/playoff/raw/fixture.json"
        playoff = json.loads(playoff_path.read_text(encoding="utf-8"))["matches"][0]
        assert playoff["home"]["officialName"] == "Spezia" and playoff["away"]["officialName"] == "Hellas Verona"
        assert playoff["homeScorePush"] == 1 and playoff["awayScorePush"] == 3
        assert {r["Team"] for r in ordered[16:18]} == {"Spezia", "Hellas Verona"}
        assert all(r["Points"] == 31 for r in ordered[16:18])
        # Show the final survival outcome without adding playoff goals or points.
        ordered[16:18] = [teams["Hellas Verona"], teams["Spezia"]]
        notes.extend([
            "Juventus: 72 points earned from results, minus 10 disciplinary points = 62 final points.",
            "FIGC decision (22 May 2023): https://figc.it/it/federazione/news/caso-plusvalenze-dieci-punti-di-penalizzazione-per-la-juventus-da-scontare-nella-corrente-stagione-sportiva/",
            "Hellas Verona is placed 17th and Spezia 18th to reflect the final relegation-playoff outcome, overriding regular-season head-to-head order.",
            "Playoff: Spezia 1-3 Hellas Verona, 11 June 2023. Both clubs retain 38 matches and 31 points in this table; playoff stats are separate.",
            "Club match report: https://www.hellasverona.it/en/news/serie-a-tim-we-did-it-spezia-hellas-verona-ends-1-3",
        ])
    for position, row in enumerate(ordered, 1):
        row["Position"] = position
    output = folder / "league_table.csv"
    (folder / "league_table_notes.txt").write_text("\n".join(notes) + "\n", encoding="utf-8")
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=COLUMNS)
        writer.writeheader()
        writer.writerows(ordered)
    with output.open(encoding="utf-8-sig", newline="") as handle:
        saved = csv.DictReader(handle)
        assert saved.fieldnames == COLUMNS
        assert list(saved) == [{key: str(row[key]) for key in COLUMNS} for row in ordered]
    print(f"{output}: 20 clubs, 380 matches validated")
    for row in ordered:
        print(row["Position"], row["Team"], row["Points"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("seasons", nargs="+", choices=["2021-2022", "2022-2023", "2023-2024", "2024-2025"])
    for season in parser.parse_args().seasons:
        build(season)

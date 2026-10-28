"""Reproduce the agreed Milan 2025/2026 player and team CSV layouts."""

import csv
import json
from collections import defaultdict
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RULES = json.loads((ROOT / "etl/simplification_rules.json").read_text(encoding="utf-8"))
FOLDER = ROOT / "data/processed/lega_serie_a/2025-2026/milan"


def read(path):
    with path.open(encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames, list(reader)


def save(path, columns, rows):
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)
    saved_columns, saved_rows = read(path)
    assert saved_columns == columns and saved_rows == rows


def simplify_players(folder=FOLDER):
    columns, source = read(folder / "player_match_stats_cleaned.csv")
    kept = [c for c in columns if c not in RULES["player_remove"]]
    rename = RULES["context_rename"]
    context = [c for c in kept if c in rename]
    stats = [c for c in RULES["statistic_order"] if c in kept]
    assert set(context + stats) == set(kept), "Update rules for new statistics first."
    ordered = context + stats
    output = [{rename.get(c, c): r[c] for c in ordered} for r in source]
    save(folder / "player_match_stats_simplified.csv", [rename.get(c, c) for c in ordered], output)


def team_order(metrics):
    order = RULES["statistic_order"]
    # Place team-only aliases and breakdowns beside their related player concept.
    anchors = {
        "goals-scored": "goals", "penalty-goals": "attPenGoal", "penaltyKick": "attPenGoal",
        "subsGoals": "subsInTotalGoal", "goalFromOpenPlayCross": "goalsOpenplay",
        "attIboxTarget": "attemptsIbox", "attOboxTarget": "attemptsObox",
        "total-passes": "totalPass", "passes-completed": "passes-successful",
        "Crossing Accuracy": "crosses-complete-perc", "attCorner": "corners",
        "key-passes": "totalAttAssist", "throw-ins": "totalThrows",
        "distance-covered-standing": "distance-covered", "average-speed-standing": "average-speed",
        "team_cum_dist_walk__last": "player_cum_dist_walk__last",
        "team_cum_dist_run__last": "player_cum_dist_run__last",
        "team_cum_dist_sprint__last": "player_cum_dist_sprint__last",
        "possession-perc": "touches", "possessionPercentage": "touches",
        "last15-possession-perc": "touches", "oppBoxBallsPlayedPerc": "touchesInOppBox",
        "recoveryPerc": "ballRecovery", "duels-won": "duelWon",
        "fkFoulLost": "fouls", "fkFoulWon": "fouls-suffered",
        "totalYellowCard": "yellowCard", "totalRedCard": "redCard",
        "penaltyConceded": "penaltyFoul", "lostCorners": "corners",
        "shots-faced": "totalShotsConceded", "totalSavePerc": "saves",
        "total-goalkeeper-interceptions": "total-gGoalkeeper-interceptions",
        "fisted-interceptions": "total-gGoalkeeper-interceptions",
        "held-interceptions": "total-gGoalkeeper-interceptions",
        "minutesPlayed": "minutes", "expectedGoalAgainst": "goalsConceded",
        "ownGoalAccrued": "goalsConceded", "counter-attacks": "chances-created",
        "crosses-intercepted": "interception",
    }
    def key(name):
        if name in order:
            return (order.index(name), 0, "")
        if name in anchors:
            return (order.index(anchors[name]), 1, name)
        if name.endswith("Conceded") or "Conceded" in name:
            return (order.index("goalsConceded"), 2, name)
        if "BallPossession" in name or "BallsPlayed" in name:
            return (order.index("totalBallsPlayed"), 2, name)
        # Team tracking indexes and match-state/time fields follow event statistics.
        return (len(order), 0 if name.startswith("team_") else 1, name)
    return sorted(metrics, key=key)


def simplify_teams(folder=FOLDER, expected_matches=38):
    columns, source = read(folder / "team_match_stats_cleaned.csv")
    context = {"fixture_label", "competition", "season", "matchday_number", "matchday",
               "date_local", "team", "opponent", "is_home", "team_score", "opponent_score",
               "result", "match_id", "team_id", "opponent_id"}
    # Keep one goals-scored field per side, after confirming the aliases agree.
    for row in source:
        assert row["goals"] == row["goals-scored"] == row["team_score"]
    metrics = team_order([c for c in columns if c not in context and c not in {"goals", "goals-scored"}])
    def metric_label(metric):
        return "Goals" if metric == "goals" else metric
    matches = defaultdict(list)
    for row in source:
        matches[row["match_id"]].append(row)
    output = []
    exported_by_match = {}
    for match_id, pair in matches.items():
        assert len(pair) == 2
        home = next(r for r in pair if r["is_home"].lower() == "true")
        away = next(r for r in pair if r["is_home"].lower() == "false")
        assert home["team_id"] == away["opponent_id"] and away["team_id"] == home["opponent_id"]
        assert home["team_score"] == away["opponent_score"] and away["team_score"] == home["opponent_score"]
        assert all(home[c] == away[c] for c in ["season", "matchday_number", "date_local"])
        home_goals, away_goals = int(home["team_score"]), int(away["team_score"])
        result = "Home Win" if home_goals > away_goals else "Away Win" if home_goals < away_goals else "Draw"
        assert home["result"] == ("W" if result == "Home Win" else "L" if result == "Away Win" else "D")
        assert away["result"] == ("L" if result == "Home Win" else "W" if result == "Away Win" else "D")
        row = {"Season": home["season"], "Matchday": home["matchday_number"],
               "Local Kickoff": home["date_local"], "Home Team": home["team"],
               "Away Team": away["team"], "Home Goals": home["team_score"],
               "Away Goals": away["team_score"], "Result": result}
        for side, team in (("Home", home), ("Away", away)):
            for metric in metrics:
                row[side + " " + metric_label(metric)] = team[metric]
        output.append(row)
        exported_by_match[match_id] = row
    assert len(output) == expected_matches and len(metrics) == 398
    if folder.name == "milan":
        assert all("Milan" in (r["Home Team"], r["Away Team"]) for r in output)
    # Verify every original statistic survived the pivot, including blanks and zeros.
    for original in source:
        # Matchday alone is not unique when exporting the entire league.
        row = exported_by_match[original["match_id"]]
        prefix = "Home " if original["is_home"].lower() == "true" else "Away "
        assert all(row[prefix + metric_label(m)] == original[m] for m in metrics)
    save(folder / "team_match_stats_simplified.csv", list(output[0]), output)
    print(f"Verified {len(output)} matches, {len(output[0])} columns, all {len(source)} source rows preserved.")


if __name__ == "__main__":
    simplify_players()
    simplify_teams()

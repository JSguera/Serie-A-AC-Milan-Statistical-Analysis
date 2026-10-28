"""Create historical display exports without changing source values or filling gaps."""

import argparse
from datetime import datetime

from etl.simplify_match_stats import ROOT, RULES, read, save, team_order

FOLDER = ROOT / "data/processed/lega_serie_a/2024-2025"


def order_stats(metrics):
    reference = RULES["statistic_order"]
    # These anchors control display placement only, not cross-season equivalence.
    def anchor(name):
        lower = name.lower()
        if name in reference:
            return name
        if "assist" in lower:
            return "assists" if lower.startswith("goalassist") else "totalAttAssist"
        if "conceded" in lower or "save" in lower or "catch" in lower or any(s in lower for s in ["keeper", "gksmother", "punch"]):
            return "totalShotsConceded" if "conceded" in lower else "saves"
        if lower.startswith("att") or lower.startswith("shot") or "goal" in lower:
            return "totalScoringAtt"
        if any(s in lower for s in ["pass", "launch", "layoff", "flickon", "pullback", "putthrough"]):
            return "totalPass"
        if "cross" in lower or "corner" in lower:
            return "totalCross"
        if "sprint" in lower or "speed" in lower or "dist" in lower:
            return "distance-covered"
        if any(s in lower for s in ["intercept", "clearance", "block", "tackle", "challenge"]):
            return "interception"
        if any(s in lower for s in ["foul", "offside", "dangerousplay"]):
            return "fouls"
        if any(s in lower for s in ["poss", "turnover", "touch", "overrun", "shieldball"]):
            return "possLostAll"
        return None

    known = team_order(metrics)
    def key(name):
        a = anchor(name)
        if a is None:
            return (len(reference), 0, name)
        if name in reference:
            return (reference.index(a), 0, "")
        # Keep attempt/success families adjacent for historical-only statistics.
        stem = name.removeprefix("total").removeprefix("accurate").lower()
        stage = 0 if name.startswith("total") else 1 if name.startswith("accurate") else 2
        return (reference.index(a), 1, stem, stage, name)
    return sorted(known, key=key)


def players(scope):
    folder = FOLDER / scope
    columns, source = read(folder / "player_match_stats_cleaned.csv")
    assert len({(r["match_id"], r["player_id"]) for r in source}) == len(source)
    assert len({r["match_id"] for r in source}) == (380 if scope == "league" else 38)
    if scope == "milan":
        assert all(r["team"] == "Milan" for r in source)
    rename = RULES["context_rename"]
    context = [c for c in columns if c in rename]
    metrics = order_stats([c for c in columns if c not in context and c not in RULES["player_remove"]])
    kept = context + metrics
    assert set(kept) == set(columns) - set(RULES["player_remove"])
    rows = [{rename.get(c, c): r[c] for c in kept} for r in source]
    save(folder / "player_match_stats_simplified.csv", [rename.get(c, c) for c in kept], rows)
    print(scope, "player rows:", len(rows), "columns:", len(kept))


def teams():
    columns, source = read(FOLDER / "league/team_match_stats_cleaned.csv")
    _, matches = read(FOLDER / "league/matches_cleaned.csv")
    context = {"fixture_label", "competition", "season", "matchday_number", "matchday", "date_local", "team", "opponent", "is_home", "team_score", "opponent_score", "result", "match_id", "team_id", "opponent_id"}
    redundant = {c for c in ("goals", "goals-scored") if c in columns and all(r[c] == r["team_score"] for r in source)}
    metrics = order_stats([c for c in columns if c not in context | redundant])
    lookup = {(r["match_id"], r["is_home"].lower()): r for r in source}
    assert len(lookup) == len(source) == 760
    assert len(matches) == len({r["match_id"] for r in matches}) == 380
    assert {r["match_id"] for r in source} == {r["match_id"] for r in matches}
    rows = []
    for match in matches:
        home = lookup[(match["match_id"], "true")]
        away = lookup[(match["match_id"], "false")]
        assert home["team_id"] == away["opponent_id"] and away["team_id"] == home["opponent_id"]
        assert home["team_score"] == match["home_score"] and away["team_score"] == match["away_score"]
        hg, ag = int(match["home_score"]), int(match["away_score"])
        result = "Home Win" if hg > ag else "Away Win" if hg < ag else "Draw"
        row = {"Season": match["season"], "Matchday": match["matchday_number"], "Local Kickoff": match["date_local"], "Home Team": match["home_team"], "Away Team": match["away_team"], "Home Goals": match["home_score"], "Away Goals": match["away_score"], "Result": result}
        for side, original in [("Home", home), ("Away", away)]:
            for metric in metrics:
                row[side + " " + metric] = original[metric]
        rows.append(row)
    assert len(rows) == 380
    for scope in ["league", "milan"]:
        selected = rows if scope == "league" else [r for r in rows if "Milan" in (r["Home Team"], r["Away Team"])]
        assert len(selected) == (380 if scope == "league" else 38)
        save(FOLDER / scope / "team_match_stats_simplified.csv", list(rows[0]), selected)
        print(scope, "team match rows:", len(selected), "columns:", len(rows[0]))


def main():
    global FOLDER
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--season", default="2024-2025", choices=["2021-2022", "2022-2023", "2023-2024", "2024-2025"])
    args = parser.parse_args()
    FOLDER = ROOT / "data/processed/lega_serie_a" / args.season
    for scope in ["league", "milan"]:
        players(scope)
    teams()
    for scope in ["league", "milan"]:
        _, matches = read(FOLDER / scope / "matches_cleaned.csv")
        assert len(matches) == len({r["match_id"] for r in matches}) == (380 if scope == "league" else 38)
        assert all(r["season"] == args.season.replace("-", "/") for r in matches)
        rows = [{"Matchday": r["matchday_number"], "Season": r["season"], "Date": datetime.fromisoformat(r["date_local"]).date().isoformat(), "Home Team": r["home_team"], "Away Team": r["away_team"], "Score": r["home_score"] + " \u2013 " + r["away_score"], "Stadium": r["stadium"]} for r in matches]
        save(FOLDER / scope / "matches_simplified.csv", list(rows[0]), rows)
        print(scope, "simplified results:", len(rows))


if __name__ == "__main__":
    main()

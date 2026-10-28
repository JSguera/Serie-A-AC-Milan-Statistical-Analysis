"""Collect only Milan's 2024/2025 Serie A fixtures, without match statistics."""

import json
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote

from scripts.download_lega_serie_a import (
    COMPETITION_ID, LegaClient, match_row, team_names, write_csv, write_json,
)
from scripts.clean_lega_serie_a import build_matches


def main():
    root = Path(__file__).resolve().parents[1]
    raw_dir = root / "data/raw/lega_serie_a/2024-2025/milan"
    processed_dir = root / "data/processed/lega_serie_a/2024-2025/milan"
    outputs = [raw_dir / "matches.csv", raw_dir / "manifest.json",
               raw_dir / "raw/season_matches.json", processed_dir / "matches_cleaned.csv",
               processed_dir / "matches_simplified.csv"]
    if any(path.exists() for path in outputs):
        raise RuntimeError("Output already exists; inspect it before collecting again.")

    client = LegaClient(delay=3.0)
    seasons = client.get(f"competitions/{quote(COMPETITION_ID, safe='')}/seasons")
    season = next(s for s in seasons["seasons"] if s["seasonName"] == "2024/2025")
    response = client.get(f"seasons/{quote(season['seasonId'], safe='')}/matches")
    # Identify Milan from returned team names, rather than assuming a season's team ID.
    milan_ids = {team["teamId"] for m in response["matches"]
                 for team in (m.get("home") or {}, m.get("away") or {})
                 if "milan" in team_names(team)}
    if len(milan_ids) != 1:
        raise RuntimeError("Could not uniquely identify Milan in returned fixtures.")
    team_id = milan_ids.pop()
    fixtures = [m for m in response["matches"]
                if team_id in {(m.get("home") or {}).get("teamId"),
                               (m.get("away") or {}).get("teamId")}]
    if len(fixtures) != 38 or any(m.get("status") != "FINISHED" for m in fixtures):
        raise RuntimeError("Expected 38 finished Milan league matches; nothing saved.")
    if len({m["matchId"] for m in fixtures}) != 38:
        raise RuntimeError("Duplicate match IDs; nothing saved.")
    source = [match_row(m) for m in fixtures]
    if any(r[side] is None for r in source for side in ("home_score", "away_score")):
        raise RuntimeError("Missing scores; nothing saved.")
    cleaned, _ = build_matches(source, {m["matchId"]: m for m in fixtures}, "2024/2025")
    if {int(r["matchday_number"]) for r in cleaned} != set(range(1, 39)):
        raise RuntimeError("Missing or duplicate matchdays; nothing saved.")
    simplified = [{
        "Matchday": r["matchday_number"], "Season": r["season"],
        "Date": datetime.fromisoformat(r["date_local"]).date().isoformat(),
        "Home Team": r["home_team"], "Away Team": r["away_team"],
        "Score": f"{r['home_score']} \u2013 {r['away_score']}", "Stadium": r["stadium"],
    } for r in cleaned]
    # Preserve only Milan's returned fixtures; the endpoint returns the whole schedule.
    write_json(raw_dir / "raw/season_matches.json", {"matches": fixtures})
    write_csv(raw_dir / "matches.csv", source, list(source[0]))
    write_csv(processed_dir / "matches_cleaned.csv", cleaned, list(cleaned[0]))
    write_csv(processed_dir / "matches_simplified.csv", simplified, list(simplified[0]))
    write_json(raw_dir / "manifest.json", {
        "source": "Lega Serie A statistics API", "season": "2024/2025",
        "season_id": season["seasonId"], "team": "Milan", "team_id": team_id,
        "downloaded_utc": datetime.now(timezone.utc).isoformat(),
        "team_fixture_count": len(fixtures), "finished_fixture_count": 38,
        "scope": "Matches only; no roster, playerstats or teamstats requests",
    })
    print(f"Saved 38 Milan matches to {processed_dir}")


if __name__ == "__main__":
    main()

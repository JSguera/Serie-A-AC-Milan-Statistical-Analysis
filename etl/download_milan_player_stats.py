"""Resume Milan-only 2024/2025 player stats with five seconds between requests."""

import csv
import json
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from scripts.download_lega_serie_a import API_ROOT, player_match_rows, write_csv, write_json
from scripts.clean_lega_serie_a import build_player_match_stats


def main():
    root = Path(__file__).resolve().parents[1]
    raw = root / "data/raw/lega_serie_a/2024-2025/milan"
    processed = root / "data/processed/lega_serie_a/2024-2025/milan"
    manifest = json.loads((raw / "manifest.json").read_text(encoding="utf-8"))
    fixtures = json.loads((raw / "raw/season_matches.json").read_text(encoding="utf-8"))["matches"]
    with (processed / "matches_cleaned.csv").open(encoding="utf-8-sig", newline="") as handle:
        contexts = {r["match_id"]: r for r in csv.DictReader(handle)}
    assert len(fixtures) == len(contexts) == 38
    team_id = manifest["team_id"]
    season_id = quote(manifest["season_id"], safe="")
    cache = raw / "raw/playerstats"
    cache.mkdir(parents=True, exist_ok=True)
    all_rows = []
    metrics = {}
    last_finished = time.monotonic()
    for index, match in enumerate(fixtures, 1):
        match_id = match["matchId"]
        path = cache / (match_id.rsplit("::", 1)[-1] + ".json")
        if path.exists():
            response = json.loads(path.read_text(encoding="utf-8"))
        else:
            time.sleep(max(0, 5 - (time.monotonic() - last_finished)))
            url = f"{API_ROOT}/seasons/{season_id}/match/{quote(match_id, safe='')}/playerstats?{urlencode({'locale': 'it-IT'})}"
            request = Request(url, headers={"User-Agent": "SerieAResearchDataCollector/1.0"})
            # No automatic retries: rate limits and access denials stop collection.
            with urlopen(request, timeout=30) as result:
                response = json.load(result)
            last_finished = time.monotonic()
            response["players"] = [entry for entry in response.get("players", [])
                                   if (entry.get("team") or {}).get("teamId") == team_id]
            if not response["players"] or not any(entry.get("stats") for entry in response["players"]):
                raise RuntimeError(f"No Milan player statistics for {match_id}; stopped.")
            write_json(path, response)
        match_rows = player_match_rows(response, match, team_id)
        if not match_rows:
            raise RuntimeError(f"No Milan player rows for {match_id}; stopped.")
        all_rows.extend(match_rows)
        for entry in response["players"]:
            for stat in entry.get("stats", []):
                if stat.get("statsId"):
                    metrics[stat["statsId"]] = {
                        "scope": "player", "stat_id": stat["statsId"],
                        "stat_label": stat.get("statsLabel", ""),
                        "label_abbreviation": stat.get("statsLabelAbbreviation", ""),
                        "unit": stat.get("statsUnit", ""),
                        "unit_abbreviation": stat.get("statsUnitAbbreviation", ""),
                    }
        print(f"[{index}/38] {match_rows[0]['round']}: {len(match_rows)} Milan player rows", flush=True)
    keys = {(r["match_id"], r["player_id"]) for r in all_rows}
    assert len(keys) == len(all_rows)
    assert {r["match_id"] for r in all_rows} == set(contexts)
    cleaned, fields = build_player_match_stats(all_rows, contexts)
    write_csv(raw / "player_match_stats.csv", all_rows, [
        "match_id", "date_local", "round", "team_id", "team", "player_id",
        "provider_player_id", "player", "shirt_name", "shirt_number", "position",
    ])
    write_csv(processed / "player_match_stats_cleaned.csv", cleaned, fields)
    write_csv(processed / "metric_dictionary_cleaned.csv", list(metrics.values()), [
        "scope", "stat_id", "stat_label", "label_abbreviation", "unit", "unit_abbreviation",
    ])
    write_json(raw / "player_stats_manifest.json", {
        "source": "Lega Serie A statistics API", "season": "2024/2025",
        "team_id": team_id, "match_count": 38, "player_row_count": len(cleaned),
        "unique_players": len({r["player_id"] for r in cleaned}),
        "metric_count": len(metrics), "minimum_request_spacing_seconds": 5,
        "downloaded_utc": datetime.now(timezone.utc).isoformat(),
        "scope": "Milan playerstats only; endpoint returns both teams, cached players filtered to Milan",
    })
    print(f"Saved {len(cleaned)} player rows and {len(metrics)} metrics.")


if __name__ == "__main__":
    main()

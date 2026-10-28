"""Collect a selected league season slowly, caching every complete response."""

import argparse
import csv
import hashlib
import json
import sys
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import download_lega_serie_a_league as collector
import clean_lega_serie_a as cleaner
from download_lega_serie_a import API_ROOT, write_json

RAW = ROOT / "data/raw/lega_serie_a/2024-2025/league"
PROCESSED = ROOT / "data/processed/lega_serie_a/2024-2025/league"


class CollectionStopped(BaseException):
    """Escape the old collector's continue-on-error blocks immediately."""


def selected_response(path, data):
    if RAW.parent.name != "2022-2023" or not path.endswith("/matches"):
        return data
    # The playoff is outside the 38-matchday regular-season dataset.
    fixtures = data["matches"]
    regular = [m for m in fixtures if (m.get("matchSet") or {}).get("roundId") == 1]
    excluded = [m for m in fixtures if (m.get("matchSet") or {}).get("roundId") != 1]
    assert len(regular) == len({m["matchId"] for m in regular}) == 380
    assert len(excluded) == 1 and (excluded[0].get("matchSet") or {}).get("roundId") == 2
    write_json(RAW / "raw/excluded_playoff_fixtures.json", {"matches": excluded})
    print("Selected 380 regular-season fixtures; playoff metadata saved separately.", flush=True)
    return dict(data, matches=regular)


class CachedClient:
    def __init__(self, delay):
        self.delay = max(5.0, delay)
        self.last_finished = time.monotonic()
        self.cache = RAW / "raw/response_cache"
        self.cache.mkdir(parents=True, exist_ok=True)

    def get(self, path):
        key = hashlib.sha256(path.encode()).hexdigest()
        cached = self.cache / (key + ".json")
        if cached.exists():
            return selected_response(path, json.loads(cached.read_text(encoding="utf-8"))["response"])
        time.sleep(max(0, self.delay - (time.monotonic() - self.last_finished)))
        url = f"{API_ROOT}/{path}?{urlencode({'locale': 'it-IT'})}"
        try:
            request = Request(url, headers={"User-Agent": "SerieAResearchDataCollector/1.0"})
            with urlopen(request, timeout=45) as response:
                data = json.load(response)
                status = response.status
            self.last_finished = time.monotonic()
            if path.endswith("/playerstats"):
                players = data.get("players", [])
                if not players or not any(p.get("stats") for p in players):
                    raise ValueError("Empty player statistics response")
                if len({(p.get("team") or {}).get("teamId") for p in players}) != 2:
                    raise ValueError("Player response does not contain both teams")
            if path.endswith("/teamstats") and not data.get("stats"):
                raise ValueError("Empty team statistics response")
            write_json(cached, {"path": path, "url": url, "status": status,
                               "saved_utc": datetime.now(timezone.utc).isoformat(),
                               "response": data})
            with (RAW / "request_log.jsonl").open("a", encoding="utf-8") as log:
                log.write(json.dumps({"path": path, "status": status,
                                      "time": datetime.now(timezone.utc).isoformat()}) + "\n")
            return selected_response(path, data)
        except Exception as error:
            write_json(RAW / "collection_stopped.json", {
                "path": path, "error": str(error),
                "retry_after": getattr(error, "headers", {}).get("Retry-After")
                    if getattr(error, "headers", None) else None,
                "time": datetime.now(timezone.utc).isoformat(),
                "action": "Stopped without retries. Inspect before resuming.",
            })
            raise CollectionStopped(str(error)) from error


def audit():
    cache = RAW / "raw/response_cache"
    absent = Counter()
    null = Counter()
    supplied = Counter()
    nonzero = Counter()
    metric_ids = set()
    players = 0
    conflicts = []
    for path in cache.glob("*.json"):
        record = json.loads(path.read_text(encoding="utf-8"))
        if not record["path"].endswith("/playerstats"):
            continue
        for entry in record["response"]["players"]:
            players += 1
            values = defaultdict(list)
            for stat in entry.get("stats", []):
                if stat.get("statsId"):
                    values[stat["statsId"]].append(stat.get("statsValue"))
            for metric, candidates in values.items():
                metric_ids.add(metric)
                supplied[metric] += 1
                value = candidates[-1]
                if value is None or value == "":
                    null[metric] += 1
                elif value not in (0, 0.0, "0", "0.0", []):
                    nonzero[metric] += 1
                if len({json.dumps(v, sort_keys=True) for v in candidates}) > 1:
                    conflicts.append({"endpoint": record["path"],
                                      "player_id": entry["player"].get("playerId"),
                                      "stat_id": metric, "values": candidates})
    write_json(PROCESSED / "duplicate_metric_conflicts.json", conflicts)
    coverage = [{"Variable": metric, "Player Rows": players,
                 "Supplied In Response": supplied[metric],
                 "Absent From Response": players - supplied[metric],
                 "Supplied Empty Or Null": null[metric],
                 "Nonzero Or Nonempty": nonzero[metric]} for metric in sorted(metric_ids)]
    with (PROCESSED / "player_metric_coverage.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(coverage[0]))
        writer.writeheader()
        writer.writerows(coverage)
    with (PROCESSED / "matches_cleaned.csv").open(encoding="utf-8-sig", newline="") as f:
        matches = list(csv.DictReader(f))
    with (PROCESSED / "player_match_stats_cleaned.csv").open(encoding="utf-8-sig", newline="") as f:
        player_rows = list(csv.DictReader(f))
    with (PROCESSED / "team_match_stats_cleaned.csv").open(encoding="utf-8-sig", newline="") as f:
        team_rows = list(csv.DictReader(f))
    assert len(matches) == 380 and len(team_rows) == 760
    assert len({r["match_id"] for r in player_rows}) == 380
    assert len({(r["match_id"], r["player_id"]) for r in player_rows}) == len(player_rows)
    assert len({r["team_id"] for r in player_rows}) == 20
    assert len(player_rows) == players
    print(f"VERIFIED: 380 matches, 760 team rows, {players} player rows, {len(metric_ids)} player metrics, {len(conflicts)} conflicting metric groups.", flush=True)


def main():
    global RAW, PROCESSED
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--season', default='2024/2025', choices=[
        '2020/2021', '2021/2022', '2022/2023', '2023/2024', '2024/2025',
        '2025/2026', '2026/2027'])
    parser.add_argument('--download-only', action='store_true',
                        help='Save raw data without running cleaning or the cleaned-data audit.')
    args = parser.parse_args()
    season_folder = args.season.replace('/', '-')
    RAW = ROOT / 'data/raw/lega_serie_a' / season_folder / 'league'
    PROCESSED = ROOT / 'data/processed/lega_serie_a' / season_folder / 'league'
    collector.LegaClient = CachedClient
    sys.argv = ["download_lega_serie_a_league.py", "--season", args.season,
                "--delay", "5", "--output-dir", str(RAW)]
    try:
        result = collector.main()
    except CollectionStopped as error:
        print(f"COLLECTION STOPPED: {error}. Cached progress retained.", flush=True)
        return 1
    if result:
        return result
    if args.download_only:
        print('Download complete. Cleaning deferred (--download-only).', flush=True)
        return 0
    sys.argv = ["clean_lega_serie_a.py", "--input-dir", str(RAW), "--output-dir", str(PROCESSED)]
    cleaner.main()
    audit()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

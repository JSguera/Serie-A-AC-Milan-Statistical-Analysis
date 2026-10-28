# Serie-A-AC-Milan-Statistical-Analysis
General Serie A/AC Milan EDA and eventual Hypothesis and testing

## Download Lega Serie A match data

The downloader uses the Lega Serie A statistics API to collect the selected
team's 2025/26 fixtures, per-match player statistics, and per-match team
statistics. It also saves the season roster separately so players without a
match appearance are not lost. Requests are made sequentially with a delay.

Run from the project root:

```powershell
python scripts/download_lega_serie_a.py --team "AC Milan"
```

Choose another team or season with `--team` and `--season`, for example:

```powershell
python scripts/download_lega_serie_a.py --team Inter --season 2024/2025
```

Files are written beneath `data/raw/lega_serie_a/<season>/<team>/`:

- `matches.csv`: one row per team fixture, including opponent and score.
- `team_match_stats.csv`: one row per team statistic per fixture, with the
	opponent's value alongside it.
- `player_match_stats.csv`: one row per selected-team player per fixture;
	statistic IDs become columns.
- `season_roster.csv`: the season roster returned by the league API.
- `manifest.json`: download counts and any missing match-stat responses.
- `raw/`: season match and roster responses plus per-match API responses.

The API is not documented as a stable public developer API, so the endpoint
format may change. Use this collector only within the permission you received
and the limits it specifies.

## Download a full Serie A season

The league collector downloads each finished fixture once and retains both
clubs' team and player statistics. It also saves every club's season roster.
The default request delay is 0.5 seconds.

Run from the project root:

```powershell
python scripts/download_lega_serie_a_league.py --season "2025/2026"
```

The output is written to `data/raw/lega_serie_a/2025-2026/league/`. Raw
per-match responses are gzip-compressed. Before collecting a full season, test
one matchday in its own output folder:

```powershell
python scripts/download_lega_serie_a_league.py --matchday 1 --output-dir data/raw/lega_serie_a/2025-2026/league-pilot
```

## Build cleaned analysis CSVs

The cleaner reads an existing download and writes separate, Excel-friendly
outputs beneath `data/processed/`. It does not modify the original CSVs or raw
API responses.

Run from the project root:

```powershell
python scripts/clean_lega_serie_a.py
```

To clean the full-league download into its own processed folder:

```powershell
python scripts/clean_lega_serie_a.py --input-dir data/raw/lega_serie_a/2025-2026/league --output-dir data/processed/lega_serie_a/2025-2026/league
```

For the current AC Milan 2025/26 download, this creates:

- `matches_cleaned.csv`: one row per match, including matchday number and a readable
	fixture label.
- `team_match_stats_cleaned.csv`: one row per team per match, with the opponent's
	values expanded into their own team row.
- `player_match_stats_cleaned.csv`: one row per player-match, enriched with matchday,
	opponent, home/away, score, and result context.
- `season_players_cleaned.csv`: the union of rostered players and players in match
	statistics, with a count of matches that have player-stat rows.
- `season_player_teams_cleaned.csv`: one row per player and club, preserving
	roster membership and per-club match-stat counts.
- `season_player_teams_cleaned.csv`: one row per player and club, retaining
	roster membership and match-stat counts for league-wide seasons.
- `metric_dictionary_cleaned.csv`: API statistic IDs with their supplied labels and
	units, separated by team and player metric.
- `clean_manifest.json`: output counts and basic validation details.
- `dataset_variables.txt`: table schemas, join keys, interpretation notes, and the complete
	source metric-label/unit index for this dataset.

The current API responses do not expose a confirmed minutes-played field in
the player statistics, so the cleaner does not classify players as having
played zero minutes.

## Download Milan loan-outs from Transfermarkt

The Transfermarkt downloader reads the club's season-specific transfer page,
follows loan-related transaction details, and saves loan-outs as a separate
CSV. It checks `robots.txt`, waits between requests, and stops if the site
returns an access error; it does not attempt to bypass blocks or challenges.

Run from the project root:

```powershell
python scripts/download_transfermarkt_loans.py
```

The default target is AC Milan, season 2025/26. Output is written to
`data/raw/transfermarkt/2025-2026/ac-milan/loans_out.csv`, including the
Transfermarkt player ID, destination, exact transfer date, fee text, source
URLs, and retrieval time. Keep this transaction table separate from the Lega
player table; the sources use different player IDs and loan events should not
make the season-player file harder to scan.

`robots.txt` is a crawler instruction, not a data-reuse license. Check
Transfermarkt's applicable terms and use the collected data only within the
permission and limits that apply to your research.

## Import cleaned league tables into TiDB

The importer reads `Databasepassword` from the deployment environment or the local `.env`; it never
prints or writes the password. Run a read-only connection and CSV preflight:

```powershell
python scripts/import_cleaned_data_to_tidb.py
```

Only after reviewing the dry-run counts, create the dedicated
`serie_a_analytics` schema and import the six cleaned CSVs with:

```powershell
python scripts/import_cleaned_data_to_tidb.py --apply
```

The import is repeatable: primary-key conflicts update existing rows. Data is
loaded into the project schema, not MySQL's `sys` schema. Local `.env`, virtual
environment, and data files are excluded from future Git tracking by
`.gitignore`.

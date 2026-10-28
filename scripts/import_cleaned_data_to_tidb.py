"""Import the cleaned 2025/26 league CSVs into TiDB."""

import argparse
import csv
import math
import os
import re
import ssl
from decimal import Decimal, InvalidOperation
from pathlib import Path

import pymysql


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_INPUT = ROOT / "data" / "processed" / "lega_serie_a" / "2025-2026" / "league"
DB_HOST = "gateway01.us-east-1.prod.aws.tidbcloud.com"
DB_PORT = 4000
DB_USER = "4A1s4AsTq3PM5NC.root"
DB_SCHEMA = "serie_a_analytics"
BATCH_SIZE = 200

TABLES = [
    ("matches", "matches_cleaned.csv", ("match_id",), False),
    ("team_match_stats", "team_match_stats_cleaned.csv", ("match_id", "team_id"), False),
    (
        "player_match_stats",
        "player_match_stats_cleaned.csv",
        ("match_id", "team_id", "player_id"),
        False,
    ),
    ("season_players", "season_players_cleaned.csv", ("season", "player_id"), True),
    (
        "season_player_teams",
        "season_player_teams_cleaned.csv",
        ("season", "player_id", "team_id"),
        True,
    ),
    ("metric_dictionary", "metric_dictionary_cleaned.csv", ("scope", "stat_id"), False),
]

BOOLEAN_COLUMNS = {"is_home", "in_season_roster"}
INTEGER_COLUMNS = {
    "matchday_number", "home_score", "away_score", "team_score",
    "opponent_score", "matches_with_stats",
}
IDENTIFIER_COLUMNS = {
    "match_id", "home_team_id", "away_team_id", "team_id", "opponent_id",
    "player_id", "provider_player_id", "scope", "stat_id",
}
TEXT_COLUMNS = {
    "fixture_label", "competition", "season", "matchday", "date_local", "date_utc",
    "home_team", "away_team", "team", "opponent", "result", "status", "stadium",
    "player_name", "shirt_number", "position", "nationality", "date_of_birth",
    "label_abbreviation", "stat_label", "unit", "unit_abbreviation",
}


def quote_identifier(value: str) -> str:
    return "`" + value.replace("`", "``") + "`"


def read_password(env_path: Path) -> str:
    # Hosted deployments supply this through the process environment, without a .env file.
    password = os.environ.get("Databasepassword")
    if password:
        return password
    if not env_path.is_file():
        raise FileNotFoundError(".env was not found; database password was not read")
    for line in env_path.read_text(encoding="utf-8").splitlines():
        key, separator, value = line.partition("=")
        if separator and key.strip().casefold() == "databasepassword":
            value = value.strip()
            if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
                value = value[1:-1]
            if value:
                return value
    raise ValueError("Databasepassword is missing or empty in the environment and .env")


def is_numeric(value: str) -> bool:
    try:
        number = Decimal(value)
    except InvalidOperation:
        return False
    return number.is_finite()


def inspect_csv(path: Path, add_season: bool) -> tuple[list[str], int, set[str]]:
    with path.open(newline="", encoding="utf-8-sig") as source:
        reader = csv.DictReader(source)
        source_headers = reader.fieldnames or []
        headers = (["season"] if add_season else []) + source_headers
        if not headers:
            raise ValueError(f"CSV has no header: {path.name}")
        if len(headers) > 900:
            raise ValueError(f"Too many columns for a safe MySQL table: {path.name}")
        if any(len(header) > 64 for header in headers):
            raise ValueError(f"A MySQL column name exceeds 64 characters: {path.name}")
        folded = {}
        for header in headers:
            folded.setdefault(header.casefold(), []).append(header)
        collisions = [names for names in folded.values() if len(names) > 1]
        if collisions:
            raise ValueError(f"Case-insensitive column-name collision in {path.name}: {collisions[0]}")

        candidates = set(headers) - BOOLEAN_COLUMNS - TEXT_COLUMNS - IDENTIFIER_COLUMNS
        row_count = 0
        for row in reader:
            row_count += 1
            for column in tuple(candidates):
                value = (row.get(column) or "").strip()
                if value and not is_numeric(value):
                    candidates.remove(column)
    return headers, row_count, candidates


def sql_type(column: str, numeric_columns: set[str], key_columns: tuple[str, ...]) -> str:
    if column in key_columns or column in IDENTIFIER_COLUMNS:
        return "VARCHAR(191)"
    if column in BOOLEAN_COLUMNS:
        return "TINYINT(1)"
    if column in INTEGER_COLUMNS:
        return "INT"
    if column in numeric_columns:
        return "DOUBLE"
    return "TEXT"


def create_table(cursor, table: str, headers: list[str], keys: tuple[str, ...], numeric_columns: set[str]) -> None:
    key_columns = set(keys)
    definitions = [
        f"{quote_identifier(column)} {sql_type(column, numeric_columns, keys)} "
        f"{'NOT NULL' if column in key_columns else 'NULL'}"
        for column in headers
    ]
    key_list = ", ".join(quote_identifier(key) for key in keys)
    definitions.append(f"PRIMARY KEY ({key_list})")
    sql = (
        f"CREATE TABLE IF NOT EXISTS {quote_identifier(table)} "
        f"({', '.join(definitions)}) ENGINE=InnoDB "
        "DEFAULT CHARACTER SET=utf8mb4 COLLATE=utf8mb4_unicode_ci"
    )
    cursor.execute(sql)
    cursor.execute(f"SHOW COLUMNS FROM {quote_identifier(table)}")
    actual = {row[0] for row in cursor.fetchall()}
    expected = set(headers)
    if actual != expected:
        missing = sorted(expected - actual)
        extra = sorted(actual - expected)
        raise ValueError(
            f"Existing table {table} has a different schema; missing={missing[:5]}, extra={extra[:5]}"
        )


def convert_value(value: str, column: str, numeric_columns: set[str]):
    if value == "":
        return None
    if column in BOOLEAN_COLUMNS:
        normalized = value.casefold()
        if normalized in {"true", "1", "yes"}:
            return 1
        if normalized in {"false", "0", "no"}:
            return 0
        raise ValueError(f"Invalid boolean value in {column}")
    if column in INTEGER_COLUMNS:
        return int(value)
    if column in numeric_columns:
        return float(value)
    return value


def insert_csv(
    connection,
    input_dir: Path,
    season: str,
    table: str,
    filename: str,
    headers: list[str],
    keys: tuple[str, ...],
    add_season: bool,
    numeric_columns: set[str],
) -> int:
    columns_sql = ", ".join(quote_identifier(column) for column in headers)
    placeholders = ", ".join(["%s"] * len(headers))
    key_set = set(keys)
    updates = [column for column in headers if column not in key_set]
    if updates:
        update_sql = ", ".join(
            f"{quote_identifier(column)}=VALUES({quote_identifier(column)})"
            for column in updates
        )
        suffix = f" ON DUPLICATE KEY UPDATE {update_sql}"
    else:
        suffix = ""
    sql = (
        f"INSERT INTO {quote_identifier(table)} ({columns_sql}) "
        f"VALUES ({placeholders}){suffix}"
    )

    count = 0
    batch = []
    with (input_dir / filename).open(newline="", encoding="utf-8-sig") as source:
        for source_row in csv.DictReader(source):
            row = {"season": season} if add_season else {}
            row.update(source_row)
            batch.append(tuple(convert_value(row[column], column, numeric_columns) for column in headers))
            if len(batch) >= BATCH_SIZE:
                with connection.cursor() as cursor:
                    cursor.executemany(sql, batch)
                connection.commit()
                count += len(batch)
                batch.clear()
        if batch:
            with connection.cursor() as cursor:
                cursor.executemany(sql, batch)
            connection.commit()
            count += len(batch)
    return count


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input-dir", type=Path, default=DEFAULT_INPUT)
    parser.add_argument("--schema", default=DB_SCHEMA)
    parser.add_argument("--apply", action="store_true", help="Create the project schema and import rows")
    args = parser.parse_args()
    if not re.fullmatch(r"[A-Za-z][A-Za-z0-9_]{0,62}", args.schema):
        parser.error("--schema must be a simple MySQL identifier")

    manifest_path = args.input_dir / "clean_manifest.json"
    if not manifest_path.is_file():
        parser.error(f"Clean manifest not found in {args.input_dir}")
    import json
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    season = manifest["season"]
    profiles = []
    for table, filename, keys, add_season in TABLES:
        path = args.input_dir / filename
        if not path.is_file():
            parser.error(f"Required CSV not found: {path}")
        headers, row_count, numeric_columns = inspect_csv(path, add_season)
        if add_season:
            keys = tuple(keys)
        profiles.append((table, filename, keys, add_season, headers, row_count, numeric_columns))

    password = read_password(ROOT / ".env")
    try:
        connection = pymysql.connect(
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=password,
            database="sys",
            ssl=ssl.create_default_context(),
            connect_timeout=15,
            read_timeout=60,
            write_timeout=60,
            autocommit=False,
        )
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1")
            cursor.fetchone()
            if args.apply:
                cursor.execute(
                    f"CREATE DATABASE IF NOT EXISTS {quote_identifier(args.schema)} "
                    "CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci"
                )
        connection.close()

        print(f"Connection verified. Target schema: {args.schema}")
        for table, filename, keys, add_season, headers, row_count, numeric_columns in profiles:
            print(f"  {table}: {row_count} rows, {len(headers)} columns")
        if not args.apply:
            print("Dry run only; no database schema or rows were changed. Re-run with --apply to import.")
            return 0

        connection = pymysql.connect(
            host=DB_HOST,
            port=DB_PORT,
            user=DB_USER,
            password=password,
            database=args.schema,
            ssl=ssl.create_default_context(),
            connect_timeout=15,
            read_timeout=60,
            write_timeout=60,
            autocommit=False,
        )
        for table, filename, keys, add_season, headers, row_count, numeric_columns in profiles:
            with connection.cursor() as cursor:
                create_table(cursor, table, headers, keys, numeric_columns)
            connection.commit()
            loaded = insert_csv(
                connection, args.input_dir, season, table, filename, headers,
                keys, add_season, numeric_columns,
            )
            with connection.cursor() as cursor:
                cursor.execute(f"SELECT COUNT(*) FROM {quote_identifier(table)}")
                stored = cursor.fetchone()[0]
            print(f"Imported {table}: {loaded} CSV rows; {stored} rows currently stored")
        connection.close()
        return 0
    except Exception as error:
        if "connection" in locals():
            try:
                connection.close()
            except Exception:
                pass
        code = error.args[0] if getattr(error, "args", None) and isinstance(error.args[0], int) else "n/a"
        print(f"Database import stopped: {type(error).__name__} (code {code}); details suppressed.")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

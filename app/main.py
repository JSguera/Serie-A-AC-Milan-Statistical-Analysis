import csv
import json
from functools import lru_cache
from pathlib import Path

from flask import Flask, render_template, request
from pymysql.cursors import DictCursor
from app.db import get_connection

app = Flask(__name__)
DATA = Path(__file__).resolve().parents[1] / 'data/processed/lega_serie_a'
SEASONS = ('2025/2026', '2024/2025', '2023/2024')


@app.template_filter('club_name')
def club_name(value):
    return 'Inter' if value == 'Internazionale' else value


@app.context_processor
def club_assets():
    path = Path(app.static_folder) / 'badges/sources.json'
    badges = json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
    return {'club_badges': badges}


@lru_cache(maxsize=8)
def read_saved_csv(path, modified):
    # Modification time refreshes previews when a CSV changes.
    with path.open(encoding='utf-8-sig', newline='') as handle:
        return list(csv.DictReader(handle))


def saved_rows(season, name):
    path = DATA / season.replace('/', '-') / 'league' / name
    return read_saved_csv(path, path.stat().st_mtime_ns) if path.exists() else []


@lru_cache(maxsize=4)
def archived_names(season, player_ids):
    names = {}
    folder = DATA.parents[1] / 'raw/lega_serie_a' / season.replace('/', '-') / 'league/raw/response_cache'
    for path in folder.glob('*.json'):
        record = json.loads(path.read_text(encoding='utf-8'))
        if not record.get('path', '').endswith('/playerstats'):
            continue
        for entry in record['response'].get('players', []):
            player = entry.get('player') or {}
            identifier = player.get('playerId')
            if identifier in player_ids:
                name = player.get('displayName') or player.get('shirtName') or ' '.join(
                    part for part in (player.get('mediaFirstName'), player.get('mediaLastName')) if part) or player.get('shortName')
                if name:
                    names[identifier] = name
        if len(names) == len(player_ids):
            break
    return names


def preview_data():
    season = request.args.get('season', SEASONS[0])
    if season not in SEASONS:
        season = SEASONS[0]
    matches = saved_rows(season, 'matches_cleaned.csv')
    players = saved_rows(season, 'player_match_stats_cleaned.csv')
    scorers = []
    # Validate omitted goals against each team's score, including opponent own goals.
    goal_totals, own_goals = {}, {}
    for row in players:
        key = (row['match_id'], row['team_id'])
        goal_totals[key] = goal_totals.get(key, 0) + int(row['goals'] or 0)
        own_goals[key] = own_goals.get(key, 0) + int(row.get('ownGoals') or 0)
    scoring_available = bool(players) and bool(matches) and all(
        goal_totals.get((m['match_id'], m[side + '_team_id']), 0)
        + own_goals.get((m['match_id'], m[other + '_team_id']), 0) == int(m[side + '_score'])
        for m in matches for side, other in [('home', 'away'), ('away', 'home')]
    )
    names = {}
    if scoring_available and any(not row['player_name'] for row in players):
        roster_path = DATA.parents[1] / 'raw/lega_serie_a' / season.replace('/', '-') / 'league/season_roster.csv'
        if roster_path.exists():
            for row in read_saved_csv(roster_path, roster_path.stat().st_mtime_ns):
                name = row.get('shirt_name') or row.get('name') or ' '.join(
                    part for part in (row.get('first_name'), row.get('last_name')) if part)
                if name:
                    names[row['player_id']] = name
        missing_names = tuple(sorted({row['player_id'] for row in players
                                     if not row['player_name'] and row['player_id'] not in names
                                     and int(row['goals'] or 0) > 0}))
        if missing_names:
            names.update(archived_names(season, missing_names))
    if scoring_available:
        totals = {}
        for row in players:
            player = totals.setdefault(row['player_id'], {
                'name': row['player_name'] or names.get(row['player_id'], 'Name unavailable'), 'teams': set(), 'goals': 0,
            })
            player['teams'].add(row['team'])
            player['goals'] += int(row['goals'] or 0)
        scorers = sorted(totals.values(), key=lambda p: (-p['goals'], p['name']))
        scorers = [dict(p, teams=', '.join(club_name(t) for t in sorted(p['teams']))) for p in scorers if p['goals']]
    clubs = sorted({m[key] for m in matches for key in ('home_team', 'away_team')})
    return dict(season=season, seasons=SEASONS, scorers=scorers,
                scoring_available=scoring_available, match_count=len(matches),
                club_count=len(clubs), team_names=clubs,
                recent=sorted(matches, key=lambda m: m['date_utc'], reverse=True),
                standings=saved_rows(season, 'league_table.csv'))


def get_matches():
    connection = get_connection()
    try:
        with connection.cursor(DictCursor) as cursor:
            cursor.execute('''
                SELECT fixture_label, competition, season, matchday_number,
                       matchday, date_local, home_team, home_score, away_team,
                       away_score, status, stadium, match_id, date_utc,
                       home_team_id, away_team_id
                FROM matches LIMIT 10
            ''')
            return list(cursor.fetchall())
    finally:
        connection.close()


@app.route('/')
def index():
    return render_template('index.html', **preview_data())


@app.route('/players')
def players():
    return render_template('explore.html', section='players', **preview_data())


@app.route('/teams')
def teams():
    return render_template('explore.html', section='teams', **preview_data())


@app.route('/standings')
def standings():
    return render_template('explore.html', section='standings', **preview_data())


@app.route('/about')
def about():
    return render_template('about.html')

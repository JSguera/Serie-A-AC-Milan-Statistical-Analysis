"""Read-only reconciliation of player omissions against team-match statistics."""

import csv
from collections import Counter, defaultdict
from decimal import Decimal, InvalidOperation
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1] / 'data/processed/lega_serie_a'
CONTEXT = {'fixture_label', 'competition', 'season', 'matchday_number', 'matchday',
           'date_local', 'team', 'opponent', 'is_home', 'team_score', 'opponent_score',
           'result', 'player_name', 'shirt_number', 'position', 'match_id', 'team_id',
           'opponent_id', 'player_id'}


def read(path):
    with path.open(encoding='utf-8-sig', newline='') as handle:
        reader = csv.DictReader(handle)
        return reader.fieldnames, list(reader)


def write(path, rows):
    with path.open('w', encoding='utf-8-sig', newline='') as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)


def number(value):
    if not value.strip():
        return None
    try:
        result = Decimal(value)
        return result if result.is_finite() else None
    except InvalidOperation:
        return None


def kind(metric):
    name = metric.lower()
    if any(s in name for s in ('perc', 'accuracy', 'efficiency', 'average-', 'maximum-',
                               'position', '__avg', '__last', 'minutes', 'minsplayed')):
        return 'NONADDITIVE_OR_TRACKING_SUMMARY'
    if 'distance' in name or name == 'sprints':
        return 'PHYSICAL_SCOPE_REVIEW'
    if 'expected' in name:
        return 'MODEL_AND_ROUNDING_REVIEW'
    if any(s in name for s in ('claim', 'saves', 'saved', 'keeper', 'punch', 'catch',
                               'goalsconceded', 'attemptsconceded', 'shotsconceded',
                               'penaltyfaced', 'penaltysave', 'cleansheet')):
        return 'GOALKEEPER_OR_EXPOSURE_REVIEW'
    return 'CANDIDATE_EVENT_COUNT'


def audit(season):
    folder = ROOT / season / 'league'
    player_columns, players = read(folder / 'player_match_stats_cleaned.csv')
    team_columns, teams = read(folder / 'team_match_stats_cleaned.csv')
    _, matches = read(folder / 'matches_cleaned.csv')
    grouped = defaultdict(list)
    for row in players:
        grouped[(row['match_id'], row['team_id'])].append(row)
    team_lookup = {(r['match_id'], r['team_id']): r for r in teams}
    assert len(team_lookup) == len(teams) == 760
    assert len({(r['match_id'], r['player_id']) for r in players}) == len(players)
    metrics = [c for c in player_columns if c not in CONTEXT]
    summaries, details = [], []
    for metric in metrics:
        category = kind(metric)
        stats = Counter()
        gaps = []
        blanks = sum(not r[metric].strip() for r in players)
        zero_rows = sum(number(r[metric]) == 0 for r in players)
        supplied_numeric = [number(r[metric]) for r in players if r[metric].strip()]
        nonnegative_integers = bool(supplied_numeric) and all(
            v is not None and v >= 0 and v == v.to_integral_value() for v in supplied_numeric)
        if metric in team_columns and category != 'NONADDITIVE_OR_TRACKING_SUMMARY':
            for key, team in team_lookup.items():
                group = grouped.get(key, [])
                missing = sum(not r[metric].strip() for r in group)
                if missing:
                    stats['Groups With Player Omissions'] += 1
                if not group:
                    stats['No Player Rows'] += 1
                    continue
                total = number(team[metric])
                values = [number(r[metric]) for r in group if r[metric].strip()]
                if total is None:
                    stats['Team Total Unavailable'] += 1
                    continue
                if any(v is None for v in values):
                    stats['Nonnumeric Groups'] += 1
                    continue
                summed = sum(values, Decimal(0))
                gap = total - summed
                stats['Comparable Groups'] += 1
                if total > 0:
                    stats['Positive Team Totals'] += 1
                stats['Exact Groups' if gap == 0 else 'Discrepant Groups'] += 1
                if gap:
                    gaps.append(abs(gap))
                    stats['Player Sum Below Team' if gap > 0 else 'Player Sum Above Team'] += 1
                if missing:
                    stats['Comparable Omission Groups'] += 1
                    if gap == 0:
                        stats['Exact Omission Groups'] += 1
                        stats['Blank Cells In Exact Groups'] += missing
                    else:
                        stats['Discrepant Omission Groups'] += 1
                if gap != 0 or missing:
                    details.append({'Variable': metric, 'Category': category,
                                    'Match ID': key[0], 'Team': team['team'],
                                    'Opponent': team['opponent'], 'Matchday': team['matchday_number'],
                                    'Team Total': str(total), 'Supplied Player Sum': str(summed),
                                    'Team Minus Player Sum': str(gap),
                                    'Blank Player Cells': missing, 'Player Rows': len(group)})
        if not blanks:
            decision = 'NO_PLAYER_BLANKS'
        elif metric not in team_columns:
            decision = 'NO_SAME_NAME_TEAM_COUNTERPART'
        elif category != 'CANDIDATE_EVENT_COUNT':
            decision = 'NOT_ELIGIBLE_FOR_SIMPLE_ZERO_INFERENCE'
        elif not nonnegative_integers:
            decision = 'NOT_VERIFIED_NONNEGATIVE_INTEGER_COUNT'
        elif not stats['Comparable Omission Groups']:
            decision = 'NO_TEAM_TOTALS_TO_CHECK_OMISSIONS'
        elif not stats['Positive Team Totals']:
            decision = 'UNINFORMATIVE_ALL_ZERO_COMPARISONS'
        elif stats['Discrepant Groups']:
            decision = 'RECONCILIATION_EXCEPTIONS_REQUIRE_REVIEW'
        elif stats['Comparable Omission Groups'] < stats['Groups With Player Omissions']:
            decision = 'PARTIAL_ZERO_CONSISTENCY_TEAM_COVERAGE_GAPS'
        else:
            decision = 'ZERO_CONSISTENT_ALL_CHECKED_GROUPS_NOT_YET_IMPUTED'
        summary = {'Variable': metric, 'Category': category, 'Decision': decision,
                   'Player Rows': len(players), 'Blank Player Cells': blanks,
                   'Explicit Zero Player Cells': zero_rows,
                   'Same Name Team Field': metric in team_columns,
                   'Nonnegative Integer Values': nonnegative_integers}
        for label in ['Comparable Groups', 'Exact Groups', 'Discrepant Groups',
                      'Groups With Player Omissions', 'Comparable Omission Groups',
                      'Exact Omission Groups', 'Discrepant Omission Groups',
                      'Blank Cells In Exact Groups', 'Team Total Unavailable',
                      'Positive Team Totals', 'Player Sum Below Team', 'Player Sum Above Team',
                      'No Player Rows', 'Nonnumeric Groups']:
            summary[label] = stats[label]
        summary['Maximum Absolute Gap'] = str(max(gaps, default=Decimal(0)))
        summaries.append(summary)
    # Goal checks account for own goals separately: team scores include opponent own goals.
    scored, own = Counter(), Counter()
    for row in players:
        key = row['match_id'], row['team_id']
        scored[key] += int(row['goals'] or 0)
        own[key] += int(row.get('ownGoals') or 0)
    goal_mismatches = 0
    for match in matches:
        for side, other in [('home', 'away'), ('away', 'home')]:
            actual = scored[(match['match_id'], match[side + '_team_id'])] + own[(match['match_id'], match[other + '_team_id'])]
            goal_mismatches += actual != int(match[side + '_score'])
    output = folder / 'omission_audit'
    output.mkdir(exist_ok=True)
    write(output / 'variable_summary.csv', summaries)
    if details:
        write(output / 'group_reconciliation.csv', details)
    decisions = Counter(r['Decision'] for r in summaries)
    zero_consistent = [r for r in summaries if r['Decision'].startswith('ZERO_CONSISTENT')]
    lines = [f'OMITTED PLAYER VALUE AUDIT - {season}', '=' * 48,
             'Local data only. No scraping, imputation or source CSV edits.',
             f'{len(players):,} player rows; {len(metrics)} metrics; 760 team-match rows.',
             f'{sum(r["Blank Player Cells"] > 0 for r in summaries)} metrics contain blanks.',
             '', 'HOW TO INTERPRET THIS REPORT',
             'A missing player value is excluded from the observed sum; it is NOT edited to zero.',
             'For nonnegative additive counts, exact team reconciliation is consistent with omitted zeros,',
             'provided player/team definitions, exposure and roster coverage agree. Arithmetic alone does',
             'not certify those assumptions or independent provider correctness.',
             'Metrics are categorized conservatively from names for screening, not approved by this audit.',
             'An entirely blank team total stays unavailable; team blanks are never assumed zero.',
             'Exact decimal arithmetic is used. Rounded/model values can differ without indicating missing events.',
             'Same-name fields can differ in scope. Duplicate IDs in the original extractor retain the last value.',
             'All-zero fields provide no informative evidence. Goalkeeper-only blanks can be inapplicable.',
             '', 'DECISION COUNTS']
    lines += [f'{key}: {count}' for key, count in sorted(decisions.items())]
    lines += ['', 'ZERO-CONSISTENT COUNT CANDIDATES (NOT AUTOMATIC FILL RULES)']
    lines += [f'{r["Variable"]}: {r["Exact Omission Groups"]} omission groups; {r["Blank Cells In Exact Groups"]:,} blank cells; {r["Team Total Unavailable"]} unavailable team totals.' for r in zero_consistent]
    lines += ['', 'GOAL ATTRIBUTION CHECK',
              f'Player goals + opponent own goals versus final scores: {760-goal_mismatches}/760 exact.',
              'This supports the scoring preview, not a blanket rule for unrelated fields.',
              '', 'FILES', 'variable_summary.csv: every metric, including those without team counterparts.',
              'group_reconciliation.csv: comparable groups with omissions or discrepancies; signed gaps.',
              'Negative gap means players sum ABOVE team total; it cannot be repaired by adding missing positive counts.']
    (output / 'README.txt').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print(season, 'decisions:', dict(decisions), flush=True)
    print('Zero consistent:', ', '.join(r['Variable'] for r in zero_consistent), flush=True)
    for metric in ['totalPass', 'accuratePass', 'goals', 'goalAssist', 'totalScoringAtt', 'totalTackle', 'distance-covered']:
        row = next(r for r in summaries if r['Variable'] == metric)
        print(metric, {k: row[k] for k in ['Blank Player Cells', 'Comparable Groups', 'Exact Groups', 'Discrepant Groups', 'Team Total Unavailable', 'Blank Cells In Exact Groups', 'Decision']}, flush=True)


if __name__ == '__main__':
    for season in ['2024-2025', '2025-2026']:
        audit(season)

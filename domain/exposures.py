"""按同镜头及色盘筛选备份帧，对高遮挡保留缺帧原因。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('take', 'frame', 'palette', 'luma', 'occluded', 'asset')
TABLE = 'exposures'


def values_for(conn, body):
    values = {
        'take': read(body, 'take', 'code'),
        'frame': read(body, 'frame', 'int:0:1000000'),
        'palette': read(body, 'palette', 'code'),
        'luma': read(body, 'luma', 'real:0:1'),
        'occluded': read(body, 'occluded', 'real:0:1'),
        'asset': read(body, 'asset', 'code'),
    }
    require(conn, 'takes', values['take'], live=True)

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM exposures_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO exposures_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
        (code, item['revision'], role, action, snapshot),
    )
    return item


def register(conn, body, role):
    code = read(body, 'code', 'code')
    expect(body, ('code', *FIELDS))
    if pick(conn, TABLE, code):
        raise BusinessError('Existing code has its own revision history', code='duplicate_code')
    values = values_for(conn, body)
    conn.execute(
        'INSERT INTO exposures(code, take, frame, palette, luma, occluded, asset) VALUES (?, ?, ?, ?, ?, ?, ?)',
        (code, *(values[name] for name in FIELDS)),
    )
    return remember(conn, code, role, 'registered')


def checked_revision(conn, body):
    code = read(body, 'code', 'code')
    previous = require(conn, TABLE, code, live=True)
    expected = read(body, 'if_revision', 'int:1:1000000000')
    if expected != previous['revision']:
        raise BusinessError('Revision moved, refresh before changing this record', code='stale_revision')
    return previous


def revise(conn, body, role):
    expect(body, ('code', 'if_revision', *FIELDS))
    previous = checked_revision(conn, body)
    values = values_for(conn, {**previous, **body})
    if all(previous[name] == values[name] for name in FIELDS):
        return previous
    conn.execute(
        'UPDATE exposures SET take=?, frame=?, palette=?, luma=?, occluded=?, asset=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE exposures SET withdrawn=1, revision=revision+1 WHERE code=?',
        (previous['code'],),
    )
    return remember(conn, previous['code'], role, 'withdrawn')


def browse(conn, body, role):
    limit = read(body, 'limit', 'int:1:100', default=30)
    cursor = read(body, 'after', 'code', default=None)
    where = ['withdrawn=0']
    values = []
    if cursor is not None:
        where.append('code > ?')
        values.append(cursor)
    for column in FIELDS:
        if column in body:
            where.append(column + '=?')
            values.append(values_for_filter(column, body))
    expect(body, ('limit', 'after', *FIELDS))
    where_sql = ' AND '.join(where)
    matches = rows(conn, f'SELECT * FROM exposures WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'take': 'code', 'frame': 'int:0:1000000', 'palette': 'code', 'luma': 'real:0:1', 'occluded': 'real:0:1', 'asset': 'code'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    from domain.takes import evaluate as neighborhood
    source = require(conn, 'takes', read(body, 'take', 'code'), live=True)
    target = read(body, 'target', 'int:0:1000000', default=source['requested'])
    window = neighborhood(conn, {'code':source['code'], 'target':target}, role)
    found, excluded = [], []
    for frame in rows(conn, 'SELECT * FROM exposures WHERE take=? AND withdrawn=0', (source['code'],)):
        if frame['frame'] not in window['frames']:
            continue
        if frame['palette'] != source['palette'] or frame['occluded'] > 0.55:
            excluded.append(frame['code'])
        else:
            found.append(frame)
    return {'status': 'candidates' if found else 'missing_backup',
            'frames': sorted(found, key=lambda row: (abs(row['frame']-target), row['code'])),
            'excluded': sorted(excluded), 'take_revision':source['revision']}

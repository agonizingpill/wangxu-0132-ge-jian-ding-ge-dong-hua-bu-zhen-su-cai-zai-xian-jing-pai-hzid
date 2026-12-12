"""按当前机位测量用三分位分段线性插值，信号修订后返回未校准。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('take', 'sensor', 'lower', 'median', 'upper', 'take_seen', 'witness')
TABLE = 'white_cards'


def values_for(conn, body):
    values = {
        'take': read(body, 'take', 'code'),
        'sensor': read(body, 'sensor', 'code'),
        'lower': read(body, 'lower', 'real:0:1'),
        'median': read(body, 'median', 'real:0:1'),
        'upper': read(body, 'upper', 'real:0:1'),
        'take_seen': read(body, 'take_seen', 'int:1:1000000'),
        'witness': read(body, 'witness', 'text'),
    }
    require(conn, 'takes', values['take'], live=True)
    if not values['lower'] < values['median'] < values['upper']:
        raise BusinessError('Luminance quantiles must strictly increase', code='collapsed_quantiles')
    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM white_cards_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO white_cards_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO white_cards(code, take, sensor, lower, median, upper, take_seen, witness) VALUES (?, ?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE white_cards SET take=?, sensor=?, lower=?, median=?, upper=?, take_seen=?, witness=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE white_cards SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM white_cards WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'take': 'code', 'sensor': 'code', 'lower': 'real:0:1', 'median': 'real:0:1', 'upper': 'real:0:1', 'take_seen': 'int:1:1000000', 'witness': 'text'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    card = require(conn, TABLE, read(body,'code','code'), live=True)
    take = require(conn, 'takes', card['take'], live=True)
    luma = read(body, 'luma', 'real:0:1')
    if take['revision'] != card['take_seen'] or take['camera'] != card['sensor']:
        return {'status':'uncalibrated','corrected':None}
    if luma <= card['median']:
        key = max(0.0, (luma-card['lower']) / (card['median']-card['lower'])) * 0.5
    else:
        key = 0.5 + min(1.0, (luma-card['median']) / (card['upper']-card['median'])) * 0.5
    return {'status':'calibrated', 'corrected':round(key,6), 'card_revision':card['revision']}

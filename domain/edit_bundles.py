"""通过排名政策、白卡及帧版本再验后向剪辑交付引用。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('curve', 'curve_seen', 'card_seen', 'expected_frame', 'asset_seen', 'station')
TABLE = 'edit_bundles'


def values_for(conn, body):
    values = {
        'curve': read(body, 'curve', 'code'),
        'curve_seen': read(body, 'curve_seen', 'int:1:1000000'),
        'card_seen': read(body, 'card_seen', 'int:1:1000000'),
        'expected_frame': read(body, 'expected_frame', 'code'),
        'asset_seen': read(body, 'asset_seen', 'int:1:1000000'),
        'station': read(body, 'station', 'text'),
    }
    require(conn, 'ranking_curves', values['curve'], live=True)
    require(conn, 'exposures', values['expected_frame'], live=True)

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM edit_bundles_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO edit_bundles_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO edit_bundles(code, curve, curve_seen, card_seen, expected_frame, asset_seen, station) VALUES (?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE edit_bundles SET curve=?, curve_seen=?, card_seen=?, expected_frame=?, asset_seen=?, station=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE edit_bundles SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM edit_bundles WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'curve': 'code', 'curve_seen': 'int:1:1000000', 'card_seen': 'int:1:1000000', 'expected_frame': 'code', 'asset_seen': 'int:1:1000000', 'station': 'text'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    from domain.ranking_curves import evaluate as rank
    bundle = require(conn,TABLE,read(body,'code','code'),live=True)
    ranked = rank(conn, {'code':bundle['curve']}, role)
    best = ranked['ranked'][0] if ranked['ranked'] else None
    if not best or (ranked['curve_revision'], ranked['card_revision'], best['frame'], best['asset_revision']) != (
            bundle['curve_seen'],bundle['card_seen'],bundle['expected_frame'],bundle['asset_seen']):
        return {'status':'reopen_cut','asset':None}
    return {'status':'deliver','asset':best['local_asset'],'station':bundle['station'],
            'versions':{'curve':ranked['curve_revision'],'card':ranked['card_revision'],'take':ranked['take_revision']}}

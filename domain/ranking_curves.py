"""以测量误差、遮挡率及帧间距精排，显示每项惩罚。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('card', 'desired', 'light_weight', 'risk_weight', 'stride_cost', 'max_error')
TABLE = 'ranking_curves'


def values_for(conn, body):
    values = {
        'card': read(body, 'card', 'code'),
        'desired': read(body, 'desired', 'real:0:1'),
        'light_weight': read(body, 'light_weight', 'real:0:10'),
        'risk_weight': read(body, 'risk_weight', 'real:0:10'),
        'stride_cost': read(body, 'stride_cost', 'real:0:5'),
        'max_error': read(body, 'max_error', 'real:0:1'),
    }
    require(conn, 'white_cards', values['card'], live=True)

    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM ranking_curves_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO ranking_curves_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO ranking_curves(code, card, desired, light_weight, risk_weight, stride_cost, max_error) VALUES (?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE ranking_curves SET card=?, desired=?, light_weight=?, risk_weight=?, stride_cost=?, max_error=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE ranking_curves SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM ranking_curves WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'card': 'code', 'desired': 'real:0:1', 'light_weight': 'real:0:10', 'risk_weight': 'real:0:10', 'stride_cost': 'real:0:5', 'max_error': 'real:0:1'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    from domain import exposures, white_cards
    curve = require(conn,TABLE,read(body,'code','code'),live=True)
    card = require(conn, 'white_cards', curve['card'])
    take = require(conn, 'takes', card['take'], live=True)
    if card['withdrawn'] or card['take_seen'] != take['revision']:
        return {'status':'needs_recalibration','ranked':[]}
    request = read(body, 'target', 'int:0:1000000', default=take['requested'])
    candidates = exposures.evaluate(conn, {'take':take['code'],'target':request}, role)
    ranked = []
    for row in candidates['frames']:
        signal = white_cards.evaluate(conn, {'code':card['code'],'luma':row['luma']}, role)
        if signal['status'] != 'calibrated':
            continue
        residual = abs(signal['corrected'] - curve['desired'])
        if residual <= curve['max_error']:
            light = residual * curve['light_weight']
            stride = abs(row['frame']-request) / take['beat'] * curve['stride_cost']
            risk = row['occluded'] * curve['risk_weight']
            ranked.append({'frame':row['code'],'local_asset':row['asset'],'cost':round(light+stride+risk,6),
                           'light_error':round(residual,6),'occlusion_penalty':round(risk,6),'asset_revision':row['revision']})
    ranked.sort(key=lambda item:(item['cost'],item['frame']))
    return {'status':'ranked' if ranked else 'manual_cut', 'ranked':ranked,'curve_revision':curve['revision'],
            'card_revision':card['revision'],'take_revision':take['revision']}

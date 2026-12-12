"""按拍摄节拍找可替换邻域，拒绝镜外候选。"""
import json
import math
from runtime.errors import BusinessError
from runtime.records import active, expect, pick, read, require, rows, terms


FIELDS = ('camera', 'start_frame', 'end_frame', 'requested', 'palette', 'beat')
TABLE = 'takes'


def values_for(conn, body):
    values = {
        'camera': read(body, 'camera', 'code'),
        'start_frame': read(body, 'start_frame', 'int:0:1000000'),
        'end_frame': read(body, 'end_frame', 'int:1:1000000'),
        'requested': read(body, 'requested', 'int:0:1000000'),
        'palette': read(body, 'palette', 'code'),
        'beat': read(body, 'beat', 'int:1:60'),
    }
    if not values['start_frame'] <= values['requested'] <= values['end_frame']:
        raise BusinessError('Requested frame must be contained by the take')
    return values


def current(conn, body, role):
    """Return the current record, including explicit withdrawal state."""
    return require(conn, TABLE, read(body, 'code', 'code'))


def revisions(conn, body, role):
    item = current(conn, body, role)
    records = rows(conn, """SELECT revision, actor_role, action, recorded_at, snapshot
        FROM takes_revisions WHERE code=? ORDER BY revision DESC""", (item['code'],))
    for row in records:
        row['snapshot'] = json.loads(row['snapshot'])
    return {'code': item['code'], 'revisions': records}


def remember(conn, code, role, action):
    item = require(conn, TABLE, code)
    snapshot = json.dumps(item, ensure_ascii=False, sort_keys=True)
    conn.execute(
        "INSERT INTO takes_revisions(code, revision, actor_role, action, snapshot) VALUES (?,?,?,?,?)",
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
        'INSERT INTO takes(code, camera, start_frame, end_frame, requested, palette, beat) VALUES (?, ?, ?, ?, ?, ?, ?)',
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
        'UPDATE takes SET camera=?, start_frame=?, end_frame=?, requested=?, palette=?, beat=?, revision=revision+1 WHERE code=?',
        (*(values[name] for name in FIELDS), previous['code']),
    )
    return remember(conn, previous['code'], role, 'revised')


def withdraw(conn, body, role):
    expect(body, ('code', 'if_revision'))
    previous = checked_revision(conn, body)
    conn.execute(
        'UPDATE takes SET withdrawn=1, revision=revision+1 WHERE code=?',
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
    matches = rows(conn, f'SELECT * FROM takes WHERE {where_sql} ORDER BY code LIMIT ?', (*values, limit + 1))
    return {'items': matches[:limit], 'next': matches[limit-1]['code'] if len(matches) > limit else None}


def values_for_filter(column, body):
    policies = {'camera': 'code', 'start_frame': 'int:0:1000000', 'end_frame': 'int:1:1000000', 'requested': 'int:0:1000000', 'palette': 'code', 'beat': 'int:1:60'}
    return read(body, column, policies[column])


def evaluate(conn, body, role):
    take = require(conn, TABLE, read(body, 'code', 'code'), live=True)
    target = read(body, 'target', 'int:0:1000000', default=take['requested'])
    if not take['start_frame'] <= target <= take['end_frame']:
        return {'status': 'cut_boundary', 'frames': []}
    beat = take['beat']
    before = max(take['start_frame'], target - 2 * beat)
    after = min(take['end_frame'], target + 2 * beat)
    frames = [frame for frame in range(before, after+1) if (frame - take['start_frame']) % beat == 0]
    frames.sort(key=lambda frame: (abs(target-frame), frame))
    return {'status': 'window', 'frames': frames, 'take_revision': take['revision'], 'target': target}

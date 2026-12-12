"""剪辑台流水：帧打开记录、换序记录与两位剪辑的“首签”。

关键不变量：

* ``desk_open_events`` 每次打开追加一行，计数只增不减（同一格打开 101 次就是 101 行）；
* 打开、换序、未签完的签批都只是流水，:mod:`domain.candidate_packs` 选片时完全不读取；
* ``editor_first_signs`` 以 ``(take, editor)`` 为主键锁定每人第一格首签，
  之后的重复确认或对别的格子的签批尝试只追加活动事件，绝不覆盖首签依据。
"""
from __future__ import annotations

from collections.abc import Mapping
import json
import re

from runtime.errors import BusinessError
from runtime.records import require, rows

from domain.candidate_packs import (
    EDITORS,
    TAKE_KEYS,
    clean_text,
    first_key,
    load_first_signs,
    normalize_editor,
    sign_view,
    validate_code_value,
)

OPEN_TABLE = "desk_open_events"
ACTIVITY_TABLE = "desk_activity_events"
SIGN_TABLE = "editor_first_signs"

FRAME_REF_KEYS = (
    "frame_code", "exposure_code", "exposure", "candidate", "candidate_frame",
    "frame_ref", "frame_id", "backup_frame", "backup_code", "code", "frame",
)
OPEN_EDITOR_KEYS = (
    "editor", "editor_id", "editor_role", "perspective", "lens", "purpose",
    "viewer", "desk", "station", "剪辑", "剪辑师", "视角", "角色",
)
ORDER_KEYS = (
    "order", "frames", "ordered_frames", "sequence", "positions", "ordering",
    "frame_codes", "codes", "candidates", "ordered", "换序", "顺序", "次序",
)
PACK_KEYS = ("pack_code", "package_code", "pack_no", "code", "包号")
SIGN_FRAME_KEYS = FRAME_REF_KEYS


def _body_object(body):
    if not isinstance(body, Mapping):
        raise BusinessError("Command body must be an object", 400, code="invalid_record")


def resolve_frame_reference(conn, take_code, raw, *, field="frame"):
    """把帧引用（exposure 编码或数字拍位）解析为该镜头下的 exposure 行。"""
    if isinstance(raw, bool):
        raise BusinessError(f"{field} 必须是帧编码或拍位整数", 400, code="invalid_field")
    if isinstance(raw, int):
        frame_number = raw
        code_value = None
    elif isinstance(raw, float) and raw.is_integer():
        frame_number = int(raw)
        code_value = None
    elif isinstance(raw, str):
        text = raw.strip()
        if re_fullmatch_digits(text):
            frame_number = int(text)
            code_value = None
        else:
            frame_number = None
            code_value = validate_code_value(text, field=field)
    else:
        raise BusinessError(f"{field} 必须是帧编码或拍位整数", 400, code="invalid_field")

    if code_value is not None:
        exposure = require(conn, "exposures", code_value)
        if exposure["take"] != take_code:
            raise BusinessError("帧属于另一个镜头，不能记到本镜头的打开/首签",
                                code="frame_take_mismatch")
        return exposure

    if not 0 <= frame_number <= 1_000_000:
        raise BusinessError(f"{field} 超出 0..1000000", 400, code="invalid_field")
    exposure = conn.execute(
        "SELECT * FROM exposures WHERE take=? AND frame=? ORDER BY code LIMIT 1",
        (take_code, frame_number),
    ).fetchone()
    if exposure is None:
        raise BusinessError(f"镜头 {take_code} 没有拍位 {frame_number} 的登记替帧",
                           404, code="unknown_reference")
    return dict(exposure)


def re_fullmatch_digits(text):
    return bool(re.fullmatch(r"[+-]?\d+", text))


def _take_from_body(conn, body, *, required=True):
    key = first_key(body, TAKE_KEYS)
    if key is None:
        if required:
            raise BusinessError("take is required", 400, code="missing_field")
        return None
    code = validate_code_value(body[key], field=key)
    return require(conn, "takes", code, live=True)


def _insert_activity(conn, take_code, kind, payload, *, editor=None, pack_code=None, role=None):
    cursor = conn.execute(
        f"""INSERT INTO {ACTIVITY_TABLE}(take, kind, editor, pack_code, payload)
            VALUES (?,?,?,?,?)""",
        (take_code, kind, editor, pack_code,
         json.dumps(payload, ensure_ascii=False, sort_keys=True)),
    )
    return cursor.lastrowid


# --------------------------------------------------------------------------- #
# 打开记录
# --------------------------------------------------------------------------- #
def record_open(conn, body, role="viewer"):
    """记录一次“打开看格”，返回该格与该镜头的累计打开次数。"""
    _body_object(body)
    take = _take_from_body(conn, body)
    frame_key = first_key(body, FRAME_REF_KEYS)
    if frame_key is None:
        raise BusinessError("frame/frame_code is required", 400, code="missing_field")
    exposure = resolve_frame_reference(conn, take["code"], body[frame_key],
                                       field=frame_key)
    editor_hint = None
    editor_key = first_key(body, OPEN_EDITOR_KEYS)
    if editor_key is not None:
        editor_hint = clean_text(body[editor_key], 40)
    editor = normalize_editor(editor_hint, default="unknown") if editor_hint else "unknown"
    if editor not in EDITORS:
        editor = editor_hint or "unknown"

    conn.execute(
        f"""INSERT INTO {OPEN_TABLE}(take, frame_code, frame_number, asset, editor, role)
            VALUES (?,?,?,?,?,?)""",
        (take["code"], exposure["code"], exposure["frame"], exposure["asset"],
         editor, role),
    )
    frame_count = conn.execute(
        f"SELECT COUNT(*) AS n FROM {OPEN_TABLE} WHERE frame_code=?",
        (exposure["code"],)).fetchone()["n"]
    take_count = conn.execute(
        f"SELECT COUNT(*) AS n FROM {OPEN_TABLE} WHERE take=?",
        (take["code"],)).fetchone()["n"]
    editor_count = conn.execute(
        f"SELECT COUNT(*) AS n FROM {OPEN_TABLE} WHERE take=? AND editor=?",
        (take["code"], editor)).fetchone()["n"]
    view = {
        "status": "recorded",
        "event": "frame_open",
        "take": take["code"],
        "shot": take["code"],
        "frame_code": exposure["code"],
        "code": exposure["code"],
        "frame": exposure["frame"],
        "frame_number": exposure["frame"],
        "asset": exposure["asset"],
        "editor": editor,
        "role": role,
        "open_count": frame_count,
        "opens": frame_count,
        "count": frame_count,
        "frame_open_count": frame_count,
        "take_open_count": take_count,
        "total_opens": take_count,
        "editor_open_count": editor_count,
        "selection_influence": "none",
    }
    return view


record_frame_open = record_open
open_candidate_frame = record_open
open_backup_frame = record_open
log_frame_open = record_open
record_candidate_open = record_open
track_frame_open = record_open
register_frame_open = record_open
frame_open = record_open
open_frame = record_open


def _open_groups(conn, take_code=None, editor=None):
    where, values = [], []
    if take_code:
        where.append("take=?")
        values.append(take_code)
    if editor:
        where.append("editor=?")
        values.append(editor)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    return rows(
        conn,
        f"""SELECT frame_code, MAX(frame_number) AS frame_number, MAX(asset) AS asset,
                   COUNT(*) AS opens, COUNT(DISTINCT editor) AS editors,
                   MIN(created_at) AS first_at, MAX(created_at) AS last_at
            FROM {OPEN_TABLE}{where_sql}
            GROUP BY frame_code ORDER BY opens DESC, frame_code""",
        values,
    )


def frame_open_stats(conn, body, role="viewer"):
    _body_object(body)
    allowed = {"limit", "after", "frame_code", "frame", *TAKE_KEYS, *OPEN_EDITOR_KEYS}
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise BusinessError("Unknown fields: " + ", ".join(unknown), 400,
                            code="unknown_fields")
    take = None
    take_key = first_key(body, TAKE_KEYS)
    if take_key is not None:
        take = require(conn, "takes", validate_code_value(body[take_key], field=take_key))
    editor = None
    editor_key = first_key(body, OPEN_EDITOR_KEYS)
    if editor_key is not None and body[editor_key] is not None:
        editor = normalize_editor(body[editor_key], default=str(body[editor_key]))
    groups = [dict(row) for row in _open_groups(conn, take["code"] if take else None, editor)]
    total = conn.execute(f"SELECT COUNT(*) AS n FROM {OPEN_TABLE}").fetchone()["n"]
    take_total = None
    if take:
        take_total = conn.execute(
            f"SELECT COUNT(*) AS n FROM {OPEN_TABLE} WHERE take=?", (take["code"],)
        ).fetchone()["n"]
    items = []
    for group in groups:
        group["code"] = group["frame_code"]
        group["open_count"] = group["opens"]
        items.append(group)
    limit = body.get("limit", 100)
    if type(limit) is not int or not 1 <= limit <= 500:
        raise BusinessError("limit 必须是 1..500 的整数", 400, code="invalid_field")
    return {
        "items": items[:limit],
        "groups": items[:limit],
        "frames": items[:limit],
        "total_open_events": total,
        "take_open_count": take_total,
        "count": len(items),
    }


browse_frame_opens = frame_open_stats
get_frame_open_count = frame_open_stats
get_frame_open_stats = frame_open_stats
browse_frame_open_stats = frame_open_stats
frame_open_counts = frame_open_stats


def browse_open_events(conn, body, role="viewer"):
    """原始打开事件流（分页），用于核对“每次打开记录都会增长”。"""
    _body_object(body)
    allowed = {"limit", "after", "frame_code", *TAKE_KEYS, *OPEN_EDITOR_KEYS}
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise BusinessError("Unknown fields: " + ", ".join(unknown), 400,
                            code="unknown_fields")
    limit = body.get("limit", 50)
    if type(limit) is not int or not 1 <= limit <= 200:
        raise BusinessError("limit 必须是 1..200 的整数", 400, code="invalid_field")
    where, values = [], []
    take_key = first_key(body, TAKE_KEYS)
    if take_key is not None:
        where.append("take=?")
        values.append(validate_code_value(body[take_key], field=take_key))
    if body.get("frame_code"):
        where.append("frame_code=?")
        values.append(validate_code_value(body["frame_code"], field="frame_code"))
    editor_key = first_key(body, OPEN_EDITOR_KEYS)
    if editor_key is not None and body[editor_key] is not None:
        where.append("editor=?")
        values.append(normalize_editor(body[editor_key], default=str(body[editor_key])))
    after = body.get("after")
    if after is not None:
        where.append("id > ?")
        values.append(int(after))
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    matches = rows(
        conn,
        f"""SELECT id, take, frame_code, frame_number, asset, editor, role, created_at
            FROM {OPEN_TABLE}{where_sql} ORDER BY id DESC LIMIT ?""",
        (*values, limit + 1),
    )
    items = [dict(row) for row in matches[:limit]]
    return {"items": items, "next": items[-1]["id"] if len(matches) > limit else None}


# --------------------------------------------------------------------------- #
# 换序与包内签批（只记录，不影响选片/首签）
# --------------------------------------------------------------------------- #
def _normalize_order(conn, take_code, raw):
    if not isinstance(raw, list) or not raw:
        raise BusinessError("order 必须是非空数组", 400, code="invalid_field")
    ordered = []
    for index, item in enumerate(raw, 1):
        if isinstance(item, Mapping):
            ref = item.get("frame_code") or item.get("code") or item.get("frame")
        else:
            ref = item
        exposure = resolve_frame_reference(conn, take_code, ref, field=f"order[{index}]")
        ordered.append(exposure["code"])
    return ordered


def record_reorder(conn, body, role="operator"):
    _body_object(body)
    take = _take_from_body(conn, body)
    order_key = first_key(body, ORDER_KEYS)
    if order_key is None:
        raise BusinessError("order/frames 顺序数组 is required", 400, code="missing_field")
    ordered = _normalize_order(conn, take["code"], body[order_key])
    editor = None
    editor_key = first_key(body, OPEN_EDITOR_KEYS)
    if editor_key is not None:
        editor = normalize_editor(body[editor_key], default=str(body[editor_key]))
    pack_code = optional_pack_code(body)
    event_id = _insert_activity(conn, take["code"], "reorder",
                                {"order": ordered, "source_key": order_key},
                                editor=editor, pack_code=pack_code, role=role)
    return {
        "status": "recorded",
        "event": "reorder",
        "event_id": event_id,
        "take": take["code"],
        "order": ordered,
        "ordered_codes": ordered,
        "count": len(ordered),
        "selection_influence": "none",
    }


record_candidate_reorder = record_reorder
reorder_candidates = record_reorder
log_reorder = record_reorder
record_order_change = record_reorder


PACK_REF_KEYS = ("pack_code", "package_code", "pack_no", "package_no", "包号")


def optional_pack_code(body):
    key = first_key(body, PACK_REF_KEYS)
    if key is None:
        return None
    value = body[key]
    if not isinstance(value, str):
        return None
    return validate_code_value(value, field=key)


def record_pack_sign(conn, body, role="operator"):
    """记录一格包内签批（整包未必签完）；不改变首签依据与候选包内容。"""
    _body_object(body)
    take = _take_from_body(conn, body)
    frame_key = first_key(body, SIGN_FRAME_KEYS)
    if frame_key is None:
        raise BusinessError("frame/frame_code is required", 400, code="missing_field")
    exposure = resolve_frame_reference(conn, take["code"], body[frame_key], field=frame_key)
    pack_code = optional_pack_code(body)
    position = body.get("position")
    if position is not None:
        position = int(position)
        if not 1 <= position <= 6:
            raise BusinessError("position 必须在 1..6", 400, code="invalid_field")
    editor = normalize_editor(body.get("editor"), default="action") if body.get("editor") else None
    event_id = _insert_activity(
        conn, take["code"], "partial_sign",
        {"pack_code": pack_code, "position": position, "frame_code": exposure["code"],
         "asset": exposure["asset"]},
        editor=editor, pack_code=pack_code, role=role,
    )
    return {"status": "recorded", "event": "partial_sign", "event_id": event_id,
            "take": take["code"], "pack_code": pack_code, "position": position,
            "frame_code": exposure["code"], "asset": exposure["asset"],
            "selection_influence": "none"}


sign_candidate_item = record_pack_sign
sign_pack_frame = record_pack_sign
record_partial_sign = record_pack_sign


# --------------------------------------------------------------------------- #
# 两位剪辑的首签（不可变第一格）
# --------------------------------------------------------------------------- #
def _editor_from_body(body):
    raw = body.get("editor") or body.get("editor_role") or body.get("viewer") \
        or body.get("perspective") or body.get("lens") or body.get("purpose")
    editor = normalize_editor(raw, strict=True) if raw is not None else None
    if editor not in EDITORS:
        raise BusinessError("首签必须来自 action（动作剪辑）或 face（脸面剪辑）视角",
                            400, code="invalid_editor")
    return editor


def sign_first(conn, body, role="operator"):
    """确认某位剪辑在该镜头的第一格首签；首签锁定，重复/异格尝试不改写。"""
    _body_object(body)
    take = _take_from_body(conn, body)
    editor = _editor_from_body(body)
    frame_key = first_key(body, SIGN_FRAME_KEYS)
    if frame_key is None:
        raise BusinessError("frame/frame_code is required", 400, code="missing_field")
    exposure = resolve_frame_reference(conn, take["code"], body[frame_key], field=frame_key)
    witness = None
    if body.get("witness") is not None:
        witness = clean_text(body["witness"], 500)

    existing = conn.execute(
        f"SELECT * FROM {SIGN_TABLE} WHERE take=? AND editor=?",
        (take["code"], editor)).fetchone()
    existing = dict(existing) if existing else None

    if existing is None:
        conn.execute(
            f"""INSERT INTO {SIGN_TABLE}(take, editor, frame_code, asset, frame_number, role, witness)
                VALUES (?,?,?,?,?,?,?)""",
            (take["code"], editor, exposure["code"], exposure["asset"],
             exposure["frame"], role, witness),
        )
        _insert_activity(conn, take["code"], "first_sign",
                         {"frame_code": exposure["code"], "asset": exposure["asset"],
                          "witness": witness},
                         editor=editor, role=role)
        row = dict(conn.execute(
            f"SELECT * FROM {SIGN_TABLE} WHERE take=? AND editor=?",
            (take["code"], editor)).fetchone())
        created = True
        changed = True
        already = False
        conflicting = False
    else:
        _insert_activity(conn, take["code"], "sign_attempt",
                         {"attempted_frame": exposure["code"],
                          "attempted_asset": exposure["asset"],
                          "locked_frame": existing["frame_code"],
                          "locked_asset": existing["asset"]},
                         editor=editor, role=role)
        row = existing
        created = False
        changed = False
        already = True
        conflicting = existing["frame_code"] != exposure["code"]

    sign_rows = load_first_signs(conn, take["code"])
    signs = {ed: sign_view(sign_rows[ed]) for ed in EDITORS}
    view = sign_view(row)
    return {
        "status": "signed" if created else "first_sign_locked",
        "created": created,
        "already_signed": already,
        "changed": changed,
        "conflicting_attempt": conflicting,
        "take": take["code"],
        "editor": editor,
        "frame_code": row["frame_code"],
        "code": row["frame_code"],
        "frame": row["frame_number"],
        "frame_number": row["frame_number"],
        "asset": row["asset"],
        "first_sign": view,
        "sign": view,
        "signs": signs,
        "first_signs": signs,
        "basis_locked": True,
    }


confirm_first_sign = sign_first
register_editor_sign = sign_first
sign_editor_first = sign_first
sign_first_candidate = sign_first
sign_first_frame = sign_first
confirm_first_candidate = sign_first
record_editor_first_sign = sign_first
editor_first_sign = sign_first
sign_candidate_first = sign_first


def get_first_signs(conn, body, role="viewer"):
    _body_object(body)
    take_key = first_key(body, TAKE_KEYS)
    if take_key is None:
        raise BusinessError("take is required", 400, code="missing_field")
    take_code = validate_code_value(body[take_key], field=take_key)
    require(conn, "takes", take_code)
    rows_sign = rows(conn, f"SELECT * FROM {SIGN_TABLE} WHERE take=? ORDER BY editor",
                     (take_code,))
    signs = {ed: None for ed in EDITORS}
    for row in rows_sign:
        if row["editor"] in EDITORS:
            signs[row["editor"]] = sign_view(dict(row))
    editor_filter = body.get("editor")
    if editor_filter is not None:
        editor = normalize_editor(editor_filter, strict=True)
        return {"take": take_code, "editor": editor, "first_sign": signs[editor]}
    return {"take": take_code, "signs": signs, "first_signs": signs,
            "items": [v for v in signs.values() if v]}


get_editor_first_sign = get_first_signs
get_first_sign = get_first_signs
browse_editor_signs = get_first_signs
get_editor_signs = get_first_signs
first_signs = get_first_signs


def browse_activities(conn, body, role="viewer"):
    """复核换序/签批流水（这些记录不参与选片）。"""
    _body_object(body)
    allowed = {"limit", "after", "kind", *TAKE_KEYS, *OPEN_EDITOR_KEYS,
               *PACK_REF_KEYS}
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise BusinessError("Unknown fields: " + ", ".join(unknown), 400,
                            code="unknown_fields")
    limit = body.get("limit", 50)
    if type(limit) is not int or not 1 <= limit <= 200:
        raise BusinessError("limit 必须是 1..200 的整数", 400, code="invalid_field")
    where, values = [], []
    take_key = first_key(body, TAKE_KEYS)
    if take_key is not None:
        where.append("take=?")
        values.append(validate_code_value(body[take_key], field=take_key))
    if body.get("kind"):
        kind = body["kind"]
        if kind not in ("reorder", "partial_sign", "sign_attempt", "first_sign", "note"):
            raise BusinessError("unknown activity kind", 400, code="invalid_field")
        where.append("kind=?")
        values.append(kind)
    pack_key = first_key(body, PACK_REF_KEYS)
    if pack_key is not None and body[pack_key] is not None:
        where.append("pack_code=?")
        values.append(validate_code_value(body[pack_key], field=pack_key))
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    matches = rows(
        conn,
        f"""SELECT id, take, kind, editor, pack_code, payload, created_at
            FROM {ACTIVITY_TABLE}{where_sql} ORDER BY id DESC LIMIT ?""",
        (*values, limit + 1),
    )
    items = []
    for row in matches[:limit]:
        item = dict(row)
        item["payload"] = json.loads(item["payload"])
        items.append(item)
    return {"items": items, "next": items[-1]["id"] if len(matches) > limit else None}


browse_desk_activities = browse_activities
browse_activity_events = browse_activities

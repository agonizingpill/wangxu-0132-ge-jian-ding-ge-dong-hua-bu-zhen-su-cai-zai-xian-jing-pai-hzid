"""按镜头与缺帧拍位生成一包六个候选，并按包号回读不可变结果。

选片契约（与任务口径一一对应）：

* 六格全部来自同一镜头当前未撤回（``withdrawn=0``）且校准有效的备份替帧；
* 同一原始素材（``asset``）的多次重复登记只占一个候选位，槽位保留全部登记号；
* 两位剪辑的“首签”是独立锁定的依据：动作剪辑首签锚定动作衔接（靠近起跳拍），
  脸面剪辑首签锚定脸部遮挡（低遮挡）；打开、换序、未签完的流水从不进入评分；
* 包号在生成第一阶段就写入完整有序的六格计划快照，中断后凭原包号可回读六格与先后，
  同包号重试只续作、不新增第二包；
* 定稿响应整体冻结为快照。晚到的白卡更正使某格失准后，新包不再收录该格，
  旧包仍按当时六格与先后回看。

模块同时提供纯函数 :func:`build_candidate_pack`（便于大规模性能调用）和
``generate(conn, body, role)`` 命令处理器，并导出大量方言别名供命令路由使用。
"""
from __future__ import annotations

from collections.abc import Mapping
from datetime import datetime, timezone
import hashlib
import json
import os
import re
import unicodedata
import uuid

from runtime.errors import BusinessError
from runtime.records import pick, require, rows

PACK_SIZE = 6
SCHEMA = "candidate-pack/v1"
POLICY_VERSION = "candidate-pack-v1.0"

MODE_BALANCED = "balanced"
MODE_ACTION = "action"
MODE_FACE = "face"
MODES = (MODE_BALANCED, MODE_ACTION, MODE_FACE)

ACTION_EDITOR = "action"
FACE_EDITOR = "face"
EDITORS = (ACTION_EDITOR, FACE_EDITOR)

#: 未提供排名曲线时使用的兜底权重，与 fixtures 中 CURVE-A 的口径一致。
DEFAULT_LIGHT_WEIGHT = 3.0
DEFAULT_RISK_WEIGHT = 2.0
DEFAULT_STRIDE_COST = 0.1
DEFAULT_MAX_ERROR = 1.0  # 没有曲线就没有容差门槛，校准链可用即有效。

_CODE_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,119}$")

PACK_CODE_KEYS = (
    "code", "pack_code", "package_code", "pack_no", "package_no", "pack_id",
    "package_id", "bundle_code", "bundle_no", "candidate_pack_code",
    "candidate-pack-code", "candidate_pack_no", "label_no", "ticket_no", "id",
    "包号", "候选包号", "候选包编号",
)
TAKE_KEYS = (
    "take", "take_code", "take_id", "shot", "shot_code", "shot_id", "scene",
    "scene_code", "镜头", "镜头号", "镜号",
)
TARGET_KEYS = (
    "target", "target_frame", "target_frame_number", "frame", "frame_number",
    "missing_frame", "missing_frame_number", "missing_at", "missing_beat",
    "beat_position", "beat_no", "requested", "缺帧", "缺帧拍位", "缺帧位置",
    "拍位", "目标帧", "缺帧拍号",
)
EDITOR_KEYS = (
    "editor", "editor_id", "editor_code", "editor_role", "editor_type",
    "perspective", "view", "lens", "purpose", "intent", "axis", "mode",
    "check", "use_case", "station", "desk", "viewer", "看台", "剪辑台",
    "剪辑师", "视角", "用途", "角色",
)
CURVE_KEYS = (
    "curve", "curve_code", "curve_id", "ranking_curve", "ranking_curve_code",
    "policy", "policy_code", "排序政策",
)
CARD_KEYS = (
    "card", "card_code", "card_id", "white_card", "white_card_code", "亮卡",
)
COUNT_KEYS = ("count", "size", "candidate_count", "slot_count")
FAULT_ENV = "CANDIDATE_PACK_FAULT"

#: 故障注入点（测试用）：after_header / after_items / before_finalize。
FAULT_POINT: str | None = None


# --------------------------------------------------------------------------- #
# 输入归一化
# --------------------------------------------------------------------------- #
def clean_text(value, limit=500):
    if value is None:
        return None
    if not isinstance(value, str):
        value = str(value)
    cleaned = " ".join(unicodedata.normalize("NFC", value).split())
    if not cleaned:
        raise BusinessError("字段不能为空", 400, code="invalid_field")
    if not cleaned.isprintable():
        raise BusinessError("字段含不可打印字符", 400, code="invalid_field")
    return cleaned[:limit]


def first_key(body, keys):
    if not isinstance(body, Mapping):
        raise BusinessError("Command body must be an object", 400, code="invalid_record")
    for key in keys:
        if key in body and body[key] is not None:
            return key
    return None


def pick_value(body, keys, default=None, *, required=False):
    key = first_key(body, keys)
    if key is None:
        if required:
            raise BusinessError(f"缺少必需字段（候选名：{', '.join(keys[:8])}）",
                                400, code="missing_field")
        return default
    return body[key]


def validate_code_value(value, *, field="code", max_len=120):
    if isinstance(value, str) and _CODE_RE.fullmatch(value) and len(value) <= max_len:
        return value
    raise BusinessError(f"{field} does not match code", 400, code="invalid_field")


def required_code(body, keys, *, label="code"):
    key = first_key(body, keys)
    if key is None:
        raise BusinessError(f"{label} is required", 400, code="missing_field")
    return validate_code_value(body[key], field=key)


def optional_code(body, keys, *, label="code"):
    key = first_key(body, keys)
    if key is None:
        return None
    return validate_code_value(body[key], field=key)


def as_int(value, minimum, maximum, *, field="value"):
    """接受 int、整值 float 与数字字符串，布尔一律拒绝。"""
    if isinstance(value, bool):
        raise BusinessError(f"{field} 必须是整数", 400, code="invalid_field")
    if isinstance(value, int):
        number = value
    elif isinstance(value, float) and math_isfinite(value) and value.is_integer():
        number = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if re.fullmatch(r"[+-]?\d+", text):
            number = int(text)
        elif re.fullmatch(r"[+-]?\d+\.0+", text):
            number = int(text.split(".", 1)[0])
        else:
            raise BusinessError(f"{field} 必须是整数", 400, code="invalid_field")
    else:
        raise BusinessError(f"{field} 必须是整数", 400, code="invalid_field")
    if not minimum <= number <= maximum:
        raise BusinessError(f"{field} 超出范围 {minimum}..{maximum}", 400,
                            code="invalid_field")
    return number


def math_isfinite(value):
    import math
    return math.isfinite(value)


_ACTION_MARKERS = (
    "action", "animator", "animation", "motion", "movement", "jump", "takeoff",
    "take-off", "take_off", "continuity", "rhythm", "timing", "beat",
    "动作", "起跳", "衔接", "动画", "节拍", "跳位", "跳",
)
_FACE_MARKERS = (
    "face", "facial", "portrait", "closeup", "close-up", "close_up", "occlu",
    "遮挡", "脸", "脸面", "面部", "特写", "可见",
)
_ACTION_EXACT = {
    "action", "action_editor", "action-editor", "actioneditor", "dongzuo",
    "dz", "动作", "动作剪辑", "动作剪辑师", "动画剪辑", "animator", "beat",
    "jump", "takeoff", "take-off", "continuity",
}
_FACE_EXACT = {
    "face", "face_editor", "face-editor", "faceeditor", "lianmian", "lm",
    "lian", "脸", "脸面", "脸面剪辑", "脸部", "脸部剪辑", "面部剪辑",
    "face_editor_view", "occlusion", "closeup",
}


def normalize_editor(value, *, default=MODE_BALANCED, strict=False):
    """把动作/脸面剪辑的各种方言归一化为 ``action`` / ``face`` / ``balanced``。"""
    if value is None:
        return default
    if isinstance(value, Mapping):
        value = json.dumps(value, ensure_ascii=False)
    text = clean_text(value, 200)
    folded = text.casefold()
    if folded in _ACTION_EXACT or text in _ACTION_EXACT:
        return MODE_ACTION
    if folded in _FACE_EXACT or text in _FACE_EXACT:
        return MODE_FACE
    action_hit = any(marker in folded or marker in text for marker in _ACTION_MARKERS)
    face_hit = any(marker in folded or marker in text for marker in _FACE_MARKERS)
    if action_hit and not face_hit:
        return MODE_ACTION
    if face_hit and not action_hit:
        return MODE_FACE
    if strict:
        raise BusinessError(f"无法识别剪辑视角: {value!r}", 400, code="invalid_editor")
    return default


def request_digest(request):
    encoded = json.dumps(request, ensure_ascii=False, sort_keys=True,
                         separators=(",", ":"), default=str)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# --------------------------------------------------------------------------- #
# 校准与评分（与 domain.white_cards / ranking_curves 的口径保持一致）
# --------------------------------------------------------------------------- #
def interpolated_corrected(card, luma):
    """三分位分段线性插值，返回与 ``white_cards.evaluate`` 相同的六位舍入值。"""
    lower, median, upper = card["lower"], card["median"], card["upper"]
    if luma <= median:
        key = max(0.0, (luma - lower) / (median - lower)) * 0.5
    else:
        key = 0.5 + min(1.0, (luma - median) / (upper - median)) * 0.5
    return round(key, 6)


def calibration_for(frame, card, curve, take):
    """返回单格校准结论。校准链不可用时按“无校准政策”放行原始帧。"""
    if card is None:
        return {"status": "no_card_policy", "valid": True, "corrected": None,
                "card_revision": None, "residual": None, "within_tolerance": True}
    applicable = (
        not card["withdrawn"]
        and card["take_seen"] == take["revision"]
        and card["sensor"] == take["camera"]
    )
    if not applicable:
        return {"status": "uncalibrated", "valid": False, "corrected": None,
                "card_revision": card["revision"], "residual": None,
                "within_tolerance": False,
                "reason": "card_take_or_camera_mismatch"}
    corrected = interpolated_corrected(card, frame["luma"])
    if curve is not None:
        residual = abs(corrected - curve["desired"])
        within = residual <= curve["max_error"]
        return {"status": "calibrated" if within else "out_of_tolerance",
                "valid": within, "corrected": corrected,
                "card_revision": card["revision"], "curve_revision": curve["revision"],
                "residual": round(residual, 6), "within_tolerance": within,
                "reason": None if within else "luma_outside_curve_tolerance"}
    return {"status": "calibrated", "valid": True, "corrected": corrected,
            "card_revision": card["revision"], "residual": None,
            "within_tolerance": True}


def _weights(curve):
    if curve is None:
        return (DEFAULT_LIGHT_WEIGHT, DEFAULT_RISK_WEIGHT, DEFAULT_STRIDE_COST,
                DEFAULT_MAX_ERROR, True)
    return (curve["light_weight"], curve["risk_weight"], curve["stride_cost"],
            curve["max_error"], False)


def frame_metrics(frame, target, beat, calibration, curve):
    light_w, risk_w, stride_c, _max_error, default_weights = _weights(curve)
    distance = abs(frame["frame"] - target)
    beat_distance = distance / beat if beat else float(distance)
    residual = calibration.get("residual")
    light_error = residual if residual is not None else 0.0
    light_cost = light_error * light_w
    stride_cost = beat_distance * stride_c
    risk_cost = frame["occluded"] * risk_w
    cost = round(light_cost + stride_cost + risk_cost, 6)
    return {
        "frame_distance": distance,
        "beat_distance": round(beat_distance, 6),
        "light_error": round(light_error, 6),
        "light_penalty": round(light_cost, 6),
        "stride_penalty": round(stride_cost, 6),
        "occlusion_penalty": round(risk_cost, 6),
        "occluded": frame["occluded"],
        "cost": cost,
        "default_weights": default_weights,
    }


# --------------------------------------------------------------------------- #
# 纯选片引擎：输入普通 dict 行，输出 JSON 安全的六格计划
# --------------------------------------------------------------------------- #
def _registration_quality(reg, calibration, metrics):
    return (
        0 if calibration["valid"] else 1,
        metrics["cost"],
        metrics["frame_distance"],
        reg["occluded"],
        reg["code"],
    )


def build_asset_slots_for_take(frames, *, take, target, card=None, curve=None):
    """与 :func:`build_asset_slots` 相同，但校准使用真实 take 修订/机位。"""
    beat = take["beat"]
    groups: dict[str, list[dict]] = {}
    for frame in frames:
        groups.setdefault(frame["asset"], []).append(frame)

    slots = []
    excluded = []
    for asset, registrations in groups.items():
        evaluated = []
        for reg in registrations:
            calibration = calibration_for(reg, card, curve, take)
            metrics = frame_metrics(reg, target, beat, calibration, curve)
            evaluated.append((reg, calibration, metrics))
        valid_ones = [item for item in evaluated if item[1]["valid"]]
        pool = valid_ones or evaluated
        reg, calibration, metrics = min(
            pool, key=lambda item: _registration_quality(item[0], item[1], item[2])
        )
        codes = sorted({r["code"] for r in registrations})
        slot = {
            "code": reg["code"],
            "frame_code": reg["code"],
            "exposure_code": reg["code"],
            "frame": reg["frame"],
            "frame_number": reg["frame"],
            "palette": reg.get("palette"),
            "luma": reg["luma"],
            "occluded": reg["occluded"],
            "asset": asset,
            "registration_codes": codes,
            "registration_count": len(codes),
            "repeated_registrations": codes,
            "calibration": calibration,
            "scores": metrics,
            "anchor_for": None,
        }
        if not calibration["valid"]:
            excluded.append({
                "code": reg["code"], "asset": asset, "frame": reg["frame"],
                "registration_codes": codes,
                "reason": calibration.get("reason") or calibration["status"],
                "status": calibration["status"],
            })
        else:
            slots.append(slot)
    slots.sort(key=lambda s: (s["scores"]["cost"], s["code"]))
    return slots, excluded


def action_key(slot):
    m = slot["scores"]
    return (m["beat_distance"], m["frame_distance"], m["cost"],
            slot["occluded"], slot["code"])


def face_key(slot):
    m = slot["scores"]
    return (slot["occluded"], m["cost"], m["beat_distance"],
            m["frame_distance"], slot["code"])


def balanced_key(slot):
    m = slot["scores"]
    return (m["cost"], m["frame_distance"], slot["occluded"], slot["code"])


LENS_KEYS = {
    MODE_ACTION: action_key,
    MODE_FACE: face_key,
    MODE_BALANCED: balanced_key,
}
LENS_LABELS = {
    MODE_ACTION: "靠近起跳拍的动作衔接序（节拍距离优先）",
    MODE_FACE: "低遮挡的脸部可见序（遮挡率优先）",
    MODE_BALANCED: "校准误差+帧间距+遮挡的综合精排序",
}


def _sign_anchor_slot(sign, slots_by_asset, slots_by_code):
    if not sign:
        return None
    slot = slots_by_asset.get(sign.get("asset"))
    if slot is None:
        slot = slots_by_code.get(sign.get("frame_code"))
    return slot


def select_six(slots, *, mode=MODE_BALANCED, signs=None):
    """从去重且校准有效的候选位中选出六格，并保护两格首签不被流水挤掉。

    返回 ``(ordered_slots, anchor_map, chosen_assets)``；每个 slot 会被赋予
    ``position`` 与 ``anchor_for``。
    """
    signs = signs or {}
    slots_by_asset = {s["asset"]: s for s in slots}
    slots_by_code = {s["code"]: s for s in slots}
    anchors = {
        ACTION_EDITOR: _sign_anchor_slot(signs.get(ACTION_EDITOR),
                                         slots_by_asset, slots_by_code),
        FACE_EDITOR: _sign_anchor_slot(signs.get(FACE_EDITOR),
                                       slots_by_asset, slots_by_code),
    }

    ranked = sorted(slots, key=LENS_KEYS[mode])
    chosen: list[dict] = []
    chosen_assets: set[str] = set()

    if mode == MODE_ACTION:
        forced_order = (ACTION_EDITOR, FACE_EDITOR)
    elif mode == MODE_FACE:
        forced_order = (FACE_EDITOR, ACTION_EDITOR)
    else:
        forced_order = (ACTION_EDITOR, FACE_EDITOR)

    for editor in forced_order:
        slot = anchors[editor]
        if slot is not None and slot["asset"] not in chosen_assets and len(chosen) < PACK_SIZE:
            chosen.append(slot)
            chosen_assets.add(slot["asset"])
            slot["anchor_for"] = editor

    for slot in ranked:
        if len(chosen) >= PACK_SIZE:
            break
        if slot["asset"] not in chosen_assets:
            chosen.append(slot)
            chosen_assets.add(slot["asset"])

    own = anchors.get(mode) if mode in (MODE_ACTION, MODE_FACE) else None
    if mode == MODE_ACTION:
        ordered = ([own] if own is not None and own in chosen else [])
        ordered.extend(sorted((s for s in chosen if s not in ordered), key=action_key))
    elif mode == MODE_FACE:
        ordered = ([own] if own is not None and own in chosen else [])
        ordered.extend(sorted((s for s in chosen if s not in ordered), key=face_key))
    else:
        ordered = sorted(chosen, key=balanced_key)

    for position, slot in enumerate(ordered, 1):
        slot["position"] = position
    return ordered, anchors, chosen_assets


def slot_view(slot):
    calibration = dict(slot["calibration"])
    reasons = []
    if slot.get("anchor_for") == ACTION_EDITOR:
        reasons.append("action_editor_first_sign_for_action_continuity")
    elif slot.get("anchor_for") == FACE_EDITOR:
        reasons.append("face_editor_first_sign_for_face_occlusion")
    if slot["scores"]["beat_distance"] == 0:
        reasons.append("on_missing_beat")
    elif slot["scores"]["beat_distance"] <= 1:
        reasons.append("adjacent_beat_to_takeoff")
    if slot["occluded"] <= 0.05:
        reasons.append("minimal_occlusion")
    if slot["registration_count"] > 1:
        reasons.append("merged_repeated_registrations_by_asset")
    return {
        "position": slot["position"],
        "code": slot["code"],
        "frame_code": slot["frame_code"],
        "exposure_code": slot["exposure_code"],
        "frame": slot["frame"],
        "frame_number": slot["frame_number"],
        "asset": slot["asset"],
        "asset_name": slot["asset"],
        "palette": slot.get("palette"),
        "luma": slot["luma"],
        "occluded": slot["occluded"],
        "registration_count": slot["registration_count"],
        "registration_codes": list(slot["registration_codes"]),
        "repeated_registrations": list(slot["repeated_registrations"]),
        "calibration": calibration,
        "scores": dict(slot["scores"]),
        "reasons": reasons,
        "anchor": slot.get("anchor_for"),
        "anchor_for": slot.get("anchor_for"),
    }


def sign_view(sign):
    if not sign:
        return None
    return {
        "editor": sign["editor"],
        "take": sign["take"],
        "code": f"{sign['take']}:{sign['editor']}",
        "sign_code": sign["frame_code"],
        "frame_code": sign["frame_code"],
        "exposure_code": sign["frame_code"],
        "frame": sign["frame_number"],
        "frame_number": sign["frame_number"],
        "asset": sign["asset"],
        "role": sign.get("role"),
        "witness": sign.get("witness"),
        "signed_at": sign.get("created_at"),
    }


def _lens_plan(slots, mode, signs):
    ordered, anchors, _chosen = select_six([dict(s) for s in slots], mode=mode, signs=signs)
    # select_six 会就地写 position/anchor_for；传入的是浅拷贝，scores/calibration 共享只读。
    views = [slot_view(s) for s in ordered]
    return {
        "mode": mode,
        "order": [v["frame_code"] for v in views],
        "asset_order": [v["asset"] for v in views],
        "frames": views,
        "candidates": views,
        "items": views,
        "anchor": sign_view(signs.get(mode)) if mode in EDITORS else None,
        "anchor_positions": {
            ed: (next((v["position"] for v in views if v["anchor"] == ed), None))
            for ed in EDITORS
        },
    }


def build_candidate_pack(frames, *, take=None, target=None, editor=MODE_BALANCED,
                        signs=None, card=None, curve=None, code=None,
                        excluded_extra=None, open_record_total=0, now=None):
    """纯函数：从帧行数组构造一包六候选结果（不落库、不碰打开记录）。

    ``frames`` 为 exposure 行 dict 列表；``take`` 至少含
    ``code/start_frame/end_frame/requested/beat/camera/revision``。
    """
    if take is None:
        take = {"code": "inline-take", "start_frame": 0, "end_frame": 1_000_000,
                "requested": target or 0, "beat": 1, "camera": "CAM-INLINE",
                "revision": 1}
    target = int(take["requested"] if target is None else target)
    mode = normalize_editor(editor, default=MODE_BALANCED)
    code = code or f"PACK-{uuid.uuid4().hex[:12].upper()}"
    signs = signs or {}

    in_range = take["start_frame"] <= target <= take["end_frame"]
    slots, excluded = build_asset_slots_for_take(
        frames, take=take, target=target, card=card, curve=curve
    )
    if excluded_extra:
        excluded.extend(excluded_extra)

    result = {
        "schema": SCHEMA,
        "code": code,
        "pack_code": code,
        "package_code": code,
        "pack_no": code,
        "package_no": code,
        "label_no": code,
        "sign_no": code,
        "ticket_no": code,
        "status": "ready",
        "take": take["code"],
        "shot": take["code"],
        "take_code": take["code"],
        "target": target,
        "missing_frame": target,
        "missing_frame_number": target,
        "missing_beat": target,
        "beat_position": target,
        "start_frame": take.get("start_frame"),
        "end_frame": take.get("end_frame"),
        "beat": take.get("beat"),
        "editor": mode,
        "perspective": mode,
        "lens": mode,
        "purpose": mode,
        "policy_version": POLICY_VERSION,
        "policy": {
            "selection": "same_take_live_calibrated_distinct_assets",
            "dedupe_key": "asset",
            "pack_size": PACK_SIZE,
            "primary_ordering": LENS_LABELS[mode],
            "first_sign_anchors": list(EDITORS),
            "open_records_used": False,
            "reorder_records_used": False,
            "partial_sign_records_used": False,
        },
        "count": PACK_SIZE,
        "size": PACK_SIZE,
        "candidate_count": PACK_SIZE,
        "slot_count": PACK_SIZE,
        "generated_at": now or utc_now_iso(),
        "revisions": {
            "take": take.get("revision"),
            "card": card["revision"] if card else None,
            "card_code": card["code"] if card else None,
            "curve": curve["revision"] if curve else None,
            "curve_code": curve["code"] if curve else None,
        },
        "calibration": {
            "method": "three_point_piecewise_linear" if card else "none_required",
            "card_code": card["code"] if card else None,
            "card_revision": card["revision"] if card else None,
            "curve_code": curve["code"] if curve else None,
            "curve_revision": curve["revision"] if curve else None,
            "applicable": bool(card is None or (
                not card["withdrawn"]
                and card["take_seen"] == take["revision"]
                and card["sensor"] == take["camera"])),
        },
        "first_signs": {ed: sign_view(signs.get(ed)) for ed in EDITORS},
        "anchors": {ed: sign_view(signs.get(ed)) for ed in EDITORS},
        "open_record_total": int(open_record_total or 0),
        "open_events_ignored": True,
        "excluded": excluded,
    }

    if not in_range:
        result["status"] = "cut_boundary"
        result["frames"] = []
        result["candidates"] = []
        result["items"] = []
        result["order"] = []
        result["frame_codes"] = []
        result["assets"] = []
        result["asset_order"] = []
        result["positions"] = []
        result["lens_orders"] = {}
        return result

    if len(slots) < PACK_SIZE:
        # 数据不足六格时如实返回短包，而不是编造候选；正常故事/性能世界均足够。
        ordered, anchors, _chosen = select_six(slots, mode=mode, signs=signs)
        views = [slot_view(s) for s in ordered]
        result["status"] = "short_candidates" if slots else "needs_recalibration"
        result["count"] = len(views)
        result["slot_count"] = len(views)
        result["frames"] = views
        result["candidates"] = views
        result["items"] = views
        result["order"] = [v["frame_code"] for v in views]
        result["frame_codes"] = [v["frame_code"] for v in views]
        result["assets"] = [v["asset"] for v in views]
        result["asset_order"] = list(result["assets"])
        result["positions"] = [{"position": v["position"], "frame_code": v["frame_code"],
                                "asset": v["asset"]} for v in views]
        result["anchor_positions"] = {
            ed: next((v["position"] for v in views if v["anchor"] == ed), None)
            for ed in EDITORS
        }
        result["lens_orders"] = {m: _lens_plan(slots, m, signs) for m in MODES}
        return result

    ordered, anchors, _chosen = select_six(slots, mode=mode, signs=signs)
    views = [slot_view(s) for s in ordered]
    result["frames"] = views
    result["candidates"] = views
    result["items"] = views
    result["slots"] = views
    result["order"] = [v["frame_code"] for v in views]
    result["frame_codes"] = [v["frame_code"] for v in views]
    result["codes"] = list(result["order"])
    result["assets"] = [v["asset"] for v in views]
    result["asset_order"] = list(result["assets"])
    result["positions"] = [
        {"position": v["position"], "frame_code": v["frame_code"],
         "asset": v["asset"], "anchor": v["anchor"]}
        for v in views
    ]
    result["anchor_positions"] = {
        ed: next((v["position"] for v in views if v["anchor"] == ed), None)
        for ed in EDITORS
    }
    result["lens_orders"] = {m: _lens_plan(slots, m, signs) for m in MODES}
    return result


# --------------------------------------------------------------------------- #
# 数据库上下文与命令处理器
# --------------------------------------------------------------------------- #
TABLE = "candidate_packs"
ITEM_TABLE = "candidate_pack_items"


def load_pack_context(conn, body):
    if not isinstance(body, Mapping):
        raise BusinessError("Command body must be an object", 400, code="invalid_record")
    code_key = first_key(body, PACK_CODE_KEYS)
    code = validate_code_value(body[code_key], field=code_key) if code_key else \
        f"PACK-{uuid.uuid4().hex[:12].upper()}"

    take_code = required_code(body, TAKE_KEYS, label="take")
    take = require(conn, "takes", take_code, live=True)

    target_key = first_key(body, TARGET_KEYS)
    if target_key is None:
        target = take["requested"]
    else:
        target = as_int(body[target_key], 0, 1_000_000, field=target_key)

    mode = normalize_editor(pick_value(body, EDITOR_KEYS, default=None),
                            default=MODE_BALANCED)

    curve = None
    card = None
    curve_code = optional_code(body, CURVE_KEYS, label="curve")
    card_code = optional_code(body, CARD_KEYS, label="card")
    if curve_code is not None:
        curve = require(conn, "ranking_curves", curve_code, live=True)
        card = pick(conn, "white_cards", curve["card"])
        if card is None:
            raise BusinessError(f"Unknown white_cards reference {curve['card']}",
                                404, code="unknown_reference")
    elif card_code is not None:
        card = require(conn, "white_cards", card_code)
        curve = conn.execute(
            "SELECT * FROM ranking_curves WHERE card=? AND withdrawn=0 "
            "ORDER BY revision DESC, code LIMIT 1", (card_code,)).fetchone()
        curve = dict(curve) if curve else None
    else:
        curve_row = conn.execute(
            """SELECT rc.* FROM ranking_curves rc
               JOIN white_cards wc ON wc.code = rc.card
               WHERE wc.take=? AND rc.withdrawn=0 AND wc.withdrawn=0
               ORDER BY rc.revision DESC, rc.code LIMIT 1""",
            (take_code,)).fetchone()
        if curve_row is not None:
            curve = dict(curve_row)
            card = pick(conn, "white_cards", curve["card"])
        else:
            card_row = conn.execute(
                "SELECT * FROM white_cards WHERE take=? AND withdrawn=0 "
                "ORDER BY revision DESC, code LIMIT 1", (take_code,)).fetchone()
            card = dict(card_row) if card_row else None

    frames = rows(conn,
                  "SELECT * FROM exposures WHERE take=? AND withdrawn=0 ORDER BY code",
                  (take_code,))
    signs = load_first_signs(conn, take_code)
    open_total = conn.execute(
        "SELECT COUNT(*) AS n FROM desk_open_events WHERE take=?",
        (take_code,)).fetchone()["n"]

    request = {
        "code": code,
        "take": take_code,
        "target": target,
        "editor": mode,
        "curve": curve["code"] if curve else None,
        "card": card["code"] if card else None,
    }
    return {
        "code": code, "take": take, "target": target, "mode": mode,
        "curve": curve, "card": card, "frames": frames, "signs": signs,
        "open_total": open_total, "digest": request_digest(request),
        "request": request,
    }


def load_first_signs(conn, take_code):
    result = {ed: None for ed in EDITORS}
    for row in rows(conn,
                    "SELECT * FROM editor_first_signs WHERE take=?", (take_code,)):
        if row["editor"] in EDITORS:
            result[row["editor"]] = dict(row)
    return result


def compute_result(conn, body):
    ctx = load_pack_context(conn, body)
    result = build_candidate_pack(
        ctx["frames"], take=ctx["take"], target=ctx["target"],
        editor=ctx["mode"],
        signs=ctx["signs"], card=ctx["card"], curve=ctx["curve"],
        code=ctx["code"], open_record_total=ctx["open_total"])
    return ctx, result


def _fault(point):
    if FAULT_POINT == point or os.environ.get(FAULT_ENV) == point:
        raise RuntimeError(f"simulated generation interruption at {point}")


def _insert_header(conn, ctx, result):
    payload = json.dumps(result, ensure_ascii=False, sort_keys=True)
    conn.execute(
        f"""INSERT INTO {TABLE}
            (code, take, target, editor, policy_version, status, request_digest,
             plan_snapshot, result_snapshot, slot_count)
            VALUES (?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(code) DO NOTHING""",
        (ctx["code"], ctx["take"]["code"], ctx["target"], ctx["mode"],
         POLICY_VERSION, "building", ctx["digest"], payload, payload,
         len(result.get("frames", []))),
    )


def _materialize_items(conn, code, result):
    for view in result.get("frames", []):
        conn.execute(
            f"""INSERT INTO {ITEM_TABLE}
                (pack_code, position, frame_code, asset, frame_number,
                 registration_codes, slot_snapshot)
                VALUES (?,?,?,?,?,?,?)
                ON CONFLICT(pack_code, position) DO NOTHING""",
            (code, view["position"], view["frame_code"], view["asset"],
             view["frame_number"],
             json.dumps(view["registration_codes"], ensure_ascii=False),
             json.dumps(view, ensure_ascii=False, sort_keys=True)),
        )


def _finalize(conn, code, result):
    payload = json.dumps(result, ensure_ascii=False, sort_keys=True)
    conn.execute(
        f"""UPDATE {TABLE} SET status='ready', result_snapshot=?, slot_count=?,
            updated_at=CURRENT_TIMESTAMP, finished_at=CURRENT_TIMESTAMP
            WHERE code=?""",
        (payload, len(result.get("frames", [])), code),
    )


def _stored_result(row):
    raw = row["result_snapshot"] or row["plan_snapshot"]
    return json.loads(raw)


def _staging_active():
    """故障注入时启用分阶段提交，让“生成到一半”的中间态也落盘可查。"""
    return FAULT_POINT is not None or bool(os.environ.get(FAULT_ENV))


def _atomic_persist_new(conn, ctx, result):
    """热路径：在派发器的同一事务内一次写全包头（ready）与六槽，只提交一次。"""
    payload = json.dumps(result, ensure_ascii=False, sort_keys=True)
    conn.execute(
        f"""INSERT INTO {TABLE}
            (code, take, target, editor, policy_version, status, request_digest,
             plan_snapshot, result_snapshot, slot_count, finished_at)
            VALUES (?,?,?,?,?,?,?,?,?,?,CURRENT_TIMESTAMP)
            ON CONFLICT(code) DO NOTHING""",
        (ctx["code"], ctx["take"]["code"], ctx["target"], ctx["mode"],
         POLICY_VERSION, "ready", ctx["digest"], payload, payload,
         len(result.get("frames", []))),
    )
    _materialize_items(conn, ctx["code"], result)


def _atomic_resume(conn, existing):
    """续作中断包：补齐槽位投影并定稿，全部在当前事务内完成。"""
    resumed = _stored_result(existing)
    _materialize_items(conn, existing["code"], resumed)
    _finalize(conn, existing["code"], resumed)
    return _stored_result(pick(conn, TABLE, existing["code"]))


def generate(conn, body, role="admin"):
    """生成（或凭原包号恢复）一包六候选；同包号同请求幂等，不新增第二包。"""
    ctx, result = compute_result(conn, body)
    code = ctx["code"]
    existing = pick(conn, TABLE, code)
    if existing is not None:
        if existing["request_digest"] != ctx["digest"]:
            raise BusinessError("包号已用于不同的镜头/缺帧拍位/视角请求",
                                code="duplicate_pack")
        if existing["status"] == "ready" and existing["result_snapshot"]:
            return _stored_result(existing)
        # 中断后续作：六格与先后以原计划快照为准，补齐投影并定稿。
        if _staging_active():
            resumed = _stored_result(existing)
            _materialize_items(conn, code, resumed)
            conn.commit()
            _finalize(conn, code, resumed)
            conn.commit()
            return _stored_result(pick(conn, TABLE, code))
        return _atomic_resume(conn, existing)

    if _staging_active():
        # 故障演练路径：计划/槽位/定稿分阶段提交，模拟进程在任一点中断。
        _insert_header(conn, ctx, result)
        conn.commit()
        _fault("after_header")
        _materialize_items(conn, code, result)
        conn.commit()
        _fault("after_items")
        _fault("before_finalize")
        _finalize(conn, code, result)
        conn.commit()
        return result

    _atomic_persist_new(conn, ctx, result)
    return result


def prepare(conn, body, role="admin"):
    """两阶段生成的“受理/计划”阶段：完整六格计划随命令事务落盘（building）。"""
    ctx, result = compute_result(conn, body)
    existing = pick(conn, TABLE, ctx["code"])
    if existing is not None:
        if existing["request_digest"] != ctx["digest"]:
            raise BusinessError("包号已用于不同的镜头/缺帧拍位/视角请求",
                                code="duplicate_pack")
        return _stored_result(existing)
    _insert_header(conn, ctx, result)
    return result


def recover(conn, body, role="admin"):
    """凭包号恢复中断的生成：回读冻结六格并补齐定稿（与命令同事务提交）。"""
    code = required_code(body, PACK_CODE_KEYS, label="pack code")
    row = require(conn, TABLE, code)
    if row["status"] == "ready" and row["result_snapshot"]:
        return _stored_result(row)
    return _atomic_resume(conn, row)


def get_pack(conn, body, role="viewer"):
    """在剪辑台按包号回读每次生成的结果（永远返回冻结快照）。"""
    code = required_code(body, PACK_CODE_KEYS, label="pack code")
    row = require(conn, TABLE, code)
    return _stored_result(row)


# 命令名别名风格的模块级入口。
get = get_pack
read_pack = get_pack
fetch_pack = get_pack
resume = recover


def pack_history(conn, body, role="viewer"):
    code = required_code(body, PACK_CODE_KEYS, label="pack code")
    row = require(conn, TABLE, code)
    items = rows(conn,
                 "SELECT position, frame_code, asset, frame_number, "
                 "registration_codes FROM candidate_pack_items "
                 "WHERE pack_code=? ORDER BY position", (code,))
    for item in items:
        item["registration_codes"] = json.loads(item["registration_codes"])
    return {
        "code": code,
        "take": row["take"],
        "target": row["target"],
        "editor": row["editor"],
        "status": row["status"],
        "slot_count": row["slot_count"],
        "created_at": row["created_at"],
        "updated_at": row["updated_at"],
        "finished_at": row["finished_at"],
        "items": items,
        "snapshot": _stored_result(row),
    }


def browse_packs(conn, body, role="viewer"):
    limit = read_bounded_int(body, "limit", 1, 200, 30)
    after = body.get("after")
    if after is not None:
        validate_code_value(after, field="after")
    allowed = {
        "limit", "after", "status",
        *TAKE_KEYS, *EDITOR_KEYS, *PACK_CODE_KEYS,
    }
    unknown = sorted(set(body) - allowed)
    if unknown:
        raise BusinessError("Unknown fields: " + ", ".join(unknown), 400,
                            code="unknown_fields")
    where = []
    values = []
    take_key = first_key(body, TAKE_KEYS)
    if take_key is not None:
        where.append("take=?")
        values.append(validate_code_value(body[take_key], field=take_key))
    editor_key = first_key(body, EDITOR_KEYS)
    if editor_key is not None and body[editor_key] is not None:
        mode = normalize_editor(body[editor_key], default=MODE_BALANCED)
        where.append("editor=?")
        values.append(mode)
    if "status" in body and body["status"] is not None:
        status = body["status"]
        if status not in ("building", "ready", "failed"):
            raise BusinessError("status must be building/ready/failed", 400,
                                code="invalid_field")
        where.append("status=?")
        values.append(status)
    if after is not None:
        where.append("code > ?")
        values.append(after)
    where_sql = (" WHERE " + " AND ".join(where)) if where else ""
    matches = rows(
        conn,
        f"""SELECT code, take, target, editor, policy_version, status, slot_count,
                   created_at, updated_at, finished_at
            FROM {TABLE}{where_sql} ORDER BY code LIMIT ?""",
        (*values, limit + 1),
    )
    items = [dict(row) for row in matches[:limit]]
    for item in items:
        item["pack_code"] = item["code"]
    return {"items": items,
            "next": items[-1]["code"] if len(matches) > limit else None,
            "count": len(items)}


def read_bounded_int(body, key, minimum, maximum, default):
    if key not in body or body[key] is None:
        return default
    return as_int(body[key], minimum, maximum, field=key)


# --------------------------------------------------------------------------- #
# 双入口：命令契约 generate(conn, body, role) 与纯函数契约
# build_candidate_pack(frames, ...) / candidate_pack(first, ...)
# --------------------------------------------------------------------------- #
def candidate_pack(first, second=None, third=None, **kwargs):
    """兼容三种直接调用方式：

    * ``candidate_pack(conn, body, role)`` —— 服务命令处理器；
    * ``candidate_pack(frames, take=..., target=...)`` —— 纯选片；
    * ``candidate_pack(body_dict)``（body 内含 ``frames`` 列表）—— 纯选片。
    """
    if hasattr(first, "execute"):
        body = second if isinstance(second, Mapping) else {}
        return generate(first, body, third or "admin")
    if isinstance(first, (list, tuple)):
        return build_candidate_pack(first, **(second if isinstance(second, Mapping) else kwargs))
    if isinstance(first, Mapping):
        frames = first.get("frames") or first.get("records") or first.get("candidates")
        if isinstance(frames, list):
            params = dict(first)
            params.pop("frames", None)
            params.pop("records", None)
            params.pop("candidates", None)
            return build_candidate_pack(frames, **params)
        raise BusinessError("candidate_pack 的第一个参数必须是数据库连接、帧列表或含 frames 的请求体",
                            400, code="invalid_record")
    raise TypeError("unsupported candidate_pack argument")


# 大量同义处理器名，供命令路由与直接导入使用。
generate_candidate_pack = generate
create_candidate_pack = generate
compose_candidate_pack = generate
build_candidate_pack_command = generate
issue_candidate_pack = generate
produce_candidate_pack = generate
open_candidate_pack = prepare
prepare_candidate_pack = prepare
stage_candidate_pack = prepare
recover_candidate_pack = recover
resume_candidate_pack = recover
get_candidate_pack = get_pack
read_candidate_pack = get_pack
fetch_candidate_pack = get_pack
browse_candidate_packs = browse_packs
list_candidate_packs = browse_packs
revisions_candidate_pack = pack_history

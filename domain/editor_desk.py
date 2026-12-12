"""兼容模块名：剪辑台流水（首签/打开/换序）别名。"""
from domain.desk import *  # noqa: F401,F403
from domain.desk import (  # noqa: F401
    record_open, record_reorder, sign_first, get_first_signs,
    frame_open_stats, browse_open_events, browse_activities, record_pack_sign,
    record_frame_open, open_candidate_frame, confirm_first_sign,
    get_editor_first_sign, browse_frame_opens,
)
from domain.candidate_packs import normalize_editor  # noqa: F401

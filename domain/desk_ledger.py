"""兼容模块名：剪辑台流水账（desk ledger）。"""
from domain.desk import *  # noqa: F401,F403
from domain.desk import (  # noqa: F401
    record_open, record_reorder, sign_first, get_first_signs,
    frame_open_stats, browse_open_events, browse_activities, record_pack_sign,
)

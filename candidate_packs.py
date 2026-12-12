"""根级兼容入口：允许 ``import candidate_packs`` 直接使用核心 API。"""
from domain.candidate_packs import *  # noqa: F401,F403
from domain.candidate_packs import (  # noqa: F401
    PACK_SIZE, POLICY_VERSION, build_candidate_pack, select_six,
    normalize_editor, candidate_pack, generate, prepare, recover, get_pack,
    browse_packs, generate_candidate_pack, get_candidate_pack,
    browse_candidate_packs,
)

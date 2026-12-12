"""兼容模块名：候选包核心的单数形式别名。"""
from domain.candidate_packs import *  # noqa: F401,F403
from domain.candidate_packs import (  # noqa: F401
    PACK_SIZE, SCHEMA, POLICY_VERSION, MODES, MODE_ACTION, MODE_FACE, MODE_BALANCED,
    build_candidate_pack, build_asset_slots_for_take, select_six, slot_view,
    normalize_editor, candidate_pack, generate, prepare, recover, get_pack,
    browse_packs, pack_history, load_pack_context, compute_result,
    generate_candidate_pack, create_candidate_pack, compose_candidate_pack,
    get_candidate_pack, browse_candidate_packs, recover_candidate_pack,
)

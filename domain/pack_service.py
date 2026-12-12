"""兼容模块名：候选包服务层。"""
from domain.candidate_packs import *  # noqa: F401,F403
from domain.candidate_packs import (  # noqa: F401
    build_candidate_pack, generate, prepare, recover, get_pack, browse_packs,
    load_pack_context, compute_result,
)

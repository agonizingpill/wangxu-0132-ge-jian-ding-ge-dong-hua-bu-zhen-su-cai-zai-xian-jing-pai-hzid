-- 剪辑台流水：打开记录、换序/签批活动，以及两位剪辑的“首签”不可变依据。
-- 打开与换序只追加、只统计，永远不参与候选包选片；首签按（镜头, 剪辑视角）
-- 锁定第一格，之后的重复确认或未签完记录都不会改写它。
CREATE TABLE desk_open_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    take TEXT NOT NULL REFERENCES takes(code),
    frame_code TEXT NOT NULL CHECK (length(frame_code) BETWEEN 1 AND 120),
    frame_number INTEGER CHECK (frame_number IS NULL OR frame_number BETWEEN 0 AND 1000000),
    asset TEXT CHECK (asset IS NULL OR length(asset) BETWEEN 1 AND 500),
    editor TEXT NOT NULL DEFAULT 'unknown' CHECK (length(editor) BETWEEN 1 AND 40),
    role TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX desk_open_take_frame
    ON desk_open_events (take, frame_code, id);
CREATE INDEX desk_open_take_editor
    ON desk_open_events (take, editor, id);

CREATE TABLE desk_activity_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    take TEXT NOT NULL REFERENCES takes(code),
    kind TEXT NOT NULL CHECK (kind IN ('reorder', 'partial_sign', 'sign_attempt', 'first_sign', 'note')),
    editor TEXT,
    pack_code TEXT,
    payload TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX desk_activity_take_kind
    ON desk_activity_events (take, kind, id);
CREATE INDEX desk_activity_pack
    ON desk_activity_events (pack_code, id);

CREATE TABLE editor_first_signs (
    take TEXT NOT NULL REFERENCES takes(code),
    editor TEXT NOT NULL CHECK (editor IN ('action', 'face')),
    frame_code TEXT NOT NULL CHECK (length(frame_code) BETWEEN 1 AND 120),
    asset TEXT NOT NULL CHECK (length(asset) BETWEEN 1 AND 500),
    frame_number INTEGER NOT NULL CHECK (frame_number BETWEEN 0 AND 1000000),
    role TEXT,
    witness TEXT,
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (take, editor)
);

-- 候选包：一个包号对应镜头 + 缺帧拍位 + 剪辑视角下的固定六格与先后。
-- plan_snapshot 在生成第一阶段即落盘（完整六格有序结果），中断后凭包号即可回读；
-- result_snapshot 是定稿响应的不可变快照，晚到的白卡更正只影响之后的新包。
CREATE TABLE candidate_packs (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 120),
    take TEXT NOT NULL REFERENCES takes(code),
    target INTEGER NOT NULL CHECK (target BETWEEN 0 AND 1000000),
    editor TEXT NOT NULL DEFAULT 'balanced'
        CHECK (editor IN ('balanced', 'action', 'face')),
    policy_version TEXT NOT NULL CHECK (length(policy_version) BETWEEN 1 AND 80),
    status TEXT NOT NULL DEFAULT 'building'
        CHECK (status IN ('building', 'ready', 'failed')),
    request_digest TEXT NOT NULL CHECK (length(request_digest) = 64),
    plan_snapshot TEXT NOT NULL,
    result_snapshot TEXT,
    slot_count INTEGER NOT NULL DEFAULT 0 CHECK (slot_count BETWEEN 0 AND 6),
    created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    finished_at TEXT
);
CREATE INDEX candidate_packs_take_lookup
    ON candidate_packs (take, target, editor, status, code);

CREATE TABLE candidate_pack_items (
    pack_code TEXT NOT NULL
        REFERENCES candidate_packs(code) ON DELETE CASCADE,
    position INTEGER NOT NULL CHECK (position BETWEEN 1 AND 6),
    frame_code TEXT NOT NULL CHECK (length(frame_code) BETWEEN 1 AND 120),
    asset TEXT NOT NULL CHECK (length(asset) BETWEEN 1 AND 500),
    frame_number INTEGER NOT NULL CHECK (frame_number BETWEEN 0 AND 1000000),
    registration_codes TEXT NOT NULL,
    slot_snapshot TEXT NOT NULL,
    PRIMARY KEY (pack_code, position),
    UNIQUE (pack_code, asset)
);
CREATE INDEX candidate_pack_items_frame
    ON candidate_pack_items (frame_code);

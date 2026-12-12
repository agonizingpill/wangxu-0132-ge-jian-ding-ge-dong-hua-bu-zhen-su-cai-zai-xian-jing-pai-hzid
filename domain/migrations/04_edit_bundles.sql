-- Current edit-bundle and immutable revision evidence.
CREATE TABLE edit_bundles (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    curve TEXT NOT NULL REFERENCES ranking_curves(code) CHECK (length(curve) BETWEEN 1 AND 500),
    curve_seen INTEGER NOT NULL CHECK (curve_seen BETWEEN 1 AND 1000000),
    card_seen INTEGER NOT NULL CHECK (card_seen BETWEEN 1 AND 1000000),
    expected_frame TEXT NOT NULL REFERENCES exposures(code) CHECK (length(expected_frame) BETWEEN 1 AND 500),
    asset_seen INTEGER NOT NULL CHECK (asset_seen BETWEEN 1 AND 1000000),
    station TEXT NOT NULL CHECK (length(station) BETWEEN 1 AND 500)
);
CREATE INDEX edit_bundles_lookup
    ON edit_bundles (curve, withdrawn, code);
CREATE TABLE edit_bundles_revisions (
    code TEXT NOT NULL
        REFERENCES edit_bundles(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER edit_bundles_revision_increments
BEFORE UPDATE ON edit_bundles
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER edit_bundles_no_restore_on_update
BEFORE UPDATE ON edit_bundles
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;

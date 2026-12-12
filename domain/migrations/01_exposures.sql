-- Current backup-frame and immutable revision evidence.
CREATE TABLE exposures (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    take TEXT NOT NULL REFERENCES takes(code) CHECK (length(take) BETWEEN 1 AND 500),
    frame INTEGER NOT NULL CHECK (frame BETWEEN 0 AND 1000000),
    palette TEXT NOT NULL CHECK (length(palette) BETWEEN 1 AND 500),
    luma REAL NOT NULL CHECK (luma BETWEEN 0 AND 1),
    occluded REAL NOT NULL CHECK (occluded BETWEEN 0 AND 1),
    asset TEXT NOT NULL CHECK (length(asset) BETWEEN 1 AND 500)
);
CREATE INDEX exposures_lookup
    ON exposures (take, withdrawn, code);
CREATE TABLE exposures_revisions (
    code TEXT NOT NULL
        REFERENCES exposures(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER exposures_revision_increments
BEFORE UPDATE ON exposures
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER exposures_no_restore_on_update
BEFORE UPDATE ON exposures
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;

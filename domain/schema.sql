-- Current take and immutable revision evidence.
CREATE TABLE takes (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    camera TEXT NOT NULL CHECK (length(camera) BETWEEN 1 AND 500),
    start_frame INTEGER NOT NULL CHECK (start_frame BETWEEN 0 AND 1000000),
    end_frame INTEGER NOT NULL CHECK (end_frame BETWEEN 1 AND 1000000),
    requested INTEGER NOT NULL CHECK (requested BETWEEN 0 AND 1000000),
    palette TEXT NOT NULL CHECK (length(palette) BETWEEN 1 AND 500),
    beat INTEGER NOT NULL CHECK (beat BETWEEN 1 AND 60)
);
CREATE INDEX takes_lookup
    ON takes (camera, withdrawn, code);
CREATE TABLE takes_revisions (
    code TEXT NOT NULL
        REFERENCES takes(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER takes_revision_increments
BEFORE UPDATE ON takes
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER takes_no_restore_on_update
BEFORE UPDATE ON takes
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;

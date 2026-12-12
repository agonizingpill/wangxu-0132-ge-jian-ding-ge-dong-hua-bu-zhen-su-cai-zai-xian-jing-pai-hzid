-- Current white-card and immutable revision evidence.
CREATE TABLE white_cards (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    take TEXT NOT NULL REFERENCES takes(code) CHECK (length(take) BETWEEN 1 AND 500),
    sensor TEXT NOT NULL CHECK (length(sensor) BETWEEN 1 AND 500),
    lower REAL NOT NULL CHECK (lower BETWEEN 0 AND 1),
    median REAL NOT NULL CHECK (median BETWEEN 0 AND 1),
    upper REAL NOT NULL CHECK (upper BETWEEN 0 AND 1),
    take_seen INTEGER NOT NULL CHECK (take_seen BETWEEN 1 AND 1000000),
    witness TEXT NOT NULL CHECK (length(witness) BETWEEN 1 AND 500)
);
CREATE INDEX white_cards_lookup
    ON white_cards (take, withdrawn, code);
CREATE TABLE white_cards_revisions (
    code TEXT NOT NULL
        REFERENCES white_cards(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER white_cards_revision_increments
BEFORE UPDATE ON white_cards
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER white_cards_no_restore_on_update
BEFORE UPDATE ON white_cards
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;

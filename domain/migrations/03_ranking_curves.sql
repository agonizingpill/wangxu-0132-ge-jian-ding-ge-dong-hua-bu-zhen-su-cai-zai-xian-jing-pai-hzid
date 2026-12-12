-- Current ranking-curve and immutable revision evidence.
CREATE TABLE ranking_curves (
    code TEXT PRIMARY KEY NOT NULL
        CHECK (length(code) BETWEEN 1 AND 60),
    revision INTEGER NOT NULL DEFAULT 1
        CHECK (revision >= 1),
    withdrawn INTEGER NOT NULL DEFAULT 0
        CHECK (withdrawn IN (0, 1)),
    card TEXT NOT NULL REFERENCES white_cards(code) CHECK (length(card) BETWEEN 1 AND 500),
    desired REAL NOT NULL CHECK (desired BETWEEN 0 AND 1),
    light_weight REAL NOT NULL CHECK (light_weight BETWEEN 0 AND 10),
    risk_weight REAL NOT NULL CHECK (risk_weight BETWEEN 0 AND 10),
    stride_cost REAL NOT NULL CHECK (stride_cost BETWEEN 0 AND 5),
    max_error REAL NOT NULL CHECK (max_error BETWEEN 0 AND 1)
);
CREATE INDEX ranking_curves_lookup
    ON ranking_curves (card, withdrawn, code);
CREATE TABLE ranking_curves_revisions (
    code TEXT NOT NULL
        REFERENCES ranking_curves(code),
    revision INTEGER NOT NULL CHECK (revision >= 1),
    actor_role TEXT NOT NULL
        CHECK (actor_role IN ('admin','operator','viewer')),
    action TEXT NOT NULL
        CHECK (action IN ('registered', 'revised', 'withdrawn')),
    snapshot TEXT NOT NULL,
    recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (code, revision)
);
CREATE TRIGGER ranking_curves_revision_increments
BEFORE UPDATE ON ranking_curves
FOR EACH ROW
WHEN NEW.revision <> OLD.revision + 1 OR NEW.code <> OLD.code
BEGIN
    SELECT RAISE(ABORT, 'invalid revision step');
END;
CREATE TRIGGER ranking_curves_no_restore_on_update
BEFORE UPDATE ON ranking_curves
FOR EACH ROW
WHEN OLD.withdrawn = 1
BEGIN
    SELECT RAISE(ABORT, 'withdrawn references are read-only');
END;

VERSION = 2

SCHEMA = """
CREATE TABLE IF NOT EXISTS documents (
    id TEXT PRIMARY KEY,
    sequence INTEGER NOT NULL CHECK(sequence > 0),
    body TEXT NOT NULL,
    withdrawn INTEGER NOT NULL CHECK(withdrawn IN (0,1))
);
CREATE TABLE IF NOT EXISTS changes (
    change_no INTEGER PRIMARY KEY AUTOINCREMENT,
    document_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    body TEXT NOT NULL,
    withdrawn INTEGER NOT NULL,
    UNIQUE (document_id, sequence)
);
CREATE TABLE IF NOT EXISTS policies (
    revision INTEGER PRIMARY KEY AUTOINCREMENT,
    body TEXT NOT NULL,
    author TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS releases (
    generation INTEGER PRIMARY KEY AUTOINCREMENT,
    revision INTEGER NOT NULL REFERENCES policies(revision),
    parent INTEGER REFERENCES releases(generation),
    high_water INTEGER NOT NULL,
    checksum TEXT NOT NULL,
    reason TEXT NOT NULL,
    actor TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS release_documents (
    generation INTEGER NOT NULL REFERENCES releases(generation),
    document_id TEXT NOT NULL,
    sequence INTEGER NOT NULL,
    body TEXT NOT NULL,
    PRIMARY KEY (generation, document_id)
);
CREATE TABLE IF NOT EXISTS postings (
    generation INTEGER NOT NULL REFERENCES releases(generation),
    term TEXT NOT NULL,
    document_id TEXT NOT NULL,
    frequency INTEGER NOT NULL,
    PRIMARY KEY (generation, term, document_id)
);
CREATE TABLE IF NOT EXISTS live (
    singleton INTEGER PRIMARY KEY CHECK(singleton=1),
    generation INTEGER NOT NULL REFERENCES releases(generation)
);
CREATE TABLE IF NOT EXISTS journal (
    event INTEGER PRIMARY KEY AUTOINCREMENT,
    actor TEXT NOT NULL,
    action TEXT NOT NULL,
    generation INTEGER,
    details TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS requests (
    actor TEXT NOT NULL,
    key TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    response TEXT NOT NULL,
    PRIMARY KEY (actor, key)
);
CREATE TABLE IF NOT EXISTS impressions (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL,
    generation INTEGER NOT NULL,
    ids TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS responses (
    impression TEXT NOT NULL REFERENCES impressions(id) ON DELETE CASCADE,
    item TEXT NOT NULL,
    event TEXT NOT NULL,
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (impression, item, event)
);
CREATE INDEX IF NOT EXISTS changes_by_document ON changes(document_id, change_no DESC);
CREATE INDEX IF NOT EXISTS impression_actor ON impressions(actor, generation);
CREATE INDEX IF NOT EXISTS journal_generation ON journal(generation, event DESC);
CREATE TABLE IF NOT EXISTS referral_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    edition TEXT NOT NULL,
    referral_id TEXT NOT NULL,
    kind TEXT NOT NULL CHECK(kind IN ('found','selected','received','rejected')),
    bag_id TEXT,
    slot_id TEXT,
    minute INTEGER,
    actor TEXT NOT NULL DEFAULT 'local',
    retry_key TEXT,
    detail TEXT NOT NULL DEFAULT '{}',
    created TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    UNIQUE (edition, referral_id, kind)
);
CREATE INDEX IF NOT EXISTS referral_events_edition_kind ON referral_events(edition, kind);
CREATE INDEX IF NOT EXISTS referral_events_referral ON referral_events(edition, referral_id);
CREATE TABLE IF NOT EXISTS handovers (
    handover_no INTEGER PRIMARY KEY AUTOINCREMENT,
    station TEXT NOT NULL,
    actor TEXT NOT NULL,
    minute INTEGER,
    generation INTEGER,
    watermark INTEGER NOT NULL,
    snapshot_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
    a_found INTEGER NOT NULL CHECK(a_found >= 0),
    a_received INTEGER NOT NULL CHECK(a_received >= 0),
    a_rejected INTEGER NOT NULL CHECK(a_rejected >= 0),
    a_pending INTEGER NOT NULL CHECK(a_pending >= 0),
    b_found INTEGER NOT NULL CHECK(b_found >= 0),
    b_received INTEGER NOT NULL CHECK(b_received >= 0),
    b_rejected INTEGER NOT NULL CHECK(b_rejected >= 0),
    b_pending INTEGER NOT NULL CHECK(b_pending >= 0),
    direction TEXT NOT NULL CHECK(direction IN ('up','down','flat')),
    verdict TEXT NOT NULL CHECK(verdict IN ('a_higher','b_higher','equal')),
    staff_edition TEXT NOT NULL CHECK(staff_edition IN ('A','B')),
    tie_edition TEXT CHECK(tie_edition IN ('A','B')),
    note TEXT NOT NULL DEFAULT '',
    payload TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS handovers_station_no ON handovers(station, handover_no DESC);
"""

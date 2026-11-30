PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
INSERT OR IGNORE INTO metadata VALUES ('schema_version', '1');
CREATE TABLE IF NOT EXISTS batches (
    id TEXT PRIMARY KEY, created_at TEXT NOT NULL, city TEXT NOT NULL,
    source TEXT NOT NULL, config_json TEXT NOT NULL, state TEXT NOT NULL DEFAULT 'pending',
    elapsed_seconds REAL NOT NULL DEFAULT 0, active_started_at REAL
);
CREATE TABLE IF NOT EXISTS sites (
    id INTEGER PRIMARY KEY, identity_key TEXT NOT NULL UNIQUE, first_seen TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS organizations (
    id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL UNIQUE REFERENCES sites(id),
    name TEXT NOT NULL, role TEXT NOT NULL DEFAULT 'agency'
);
CREATE TABLE IF NOT EXISTS api_calls (
    id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(id),
    operation TEXT NOT NULL, query TEXT NOT NULL, created_at TEXT NOT NULL,
    state TEXT NOT NULL, reserved_microusd INTEGER NOT NULL,
    actual_microusd INTEGER, result_json TEXT, error TEXT,
    UNIQUE(batch_id, operation, query)
);
CREATE TABLE IF NOT EXISTS discoveries (
    id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(id),
    api_call_id INTEGER REFERENCES api_calls(id), source TEXT NOT NULL, query TEXT NOT NULL,
    observed_at TEXT NOT NULL, url TEXT NOT NULL, data_json TEXT NOT NULL,
    UNIQUE(batch_id, source, query, url)
);
CREATE TABLE IF NOT EXISTS tasks (
    id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(id),
    agency_id INTEGER NOT NULL REFERENCES organizations(id), url TEXT NOT NULL,
    kind TEXT NOT NULL, depth INTEGER NOT NULL, priority INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'pending', attempts INTEGER NOT NULL DEFAULT 0,
    error TEXT, updated_at TEXT NOT NULL,
    UNIQUE(batch_id, agency_id, kind, url)
);
CREATE TABLE IF NOT EXISTS task_edges (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL REFERENCES tasks(id),
    parent_task_id INTEGER REFERENCES tasks(id), discovery_id INTEGER REFERENCES discoveries(id),
    evidence_json TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS observations (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id),
    observed_at TEXT NOT NULL, page_json TEXT NOT NULL, extraction_json TEXT NOT NULL,
    raw_expires_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS observations_expiry ON observations(raw_expires_at);
CREATE TABLE IF NOT EXISTS relations (
    id INTEGER PRIMARY KEY, agency_id INTEGER NOT NULL REFERENCES organizations(id),
    site_id INTEGER REFERENCES sites(id), identity_key TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS claims (
    id INTEGER PRIMARY KEY, relation_id INTEGER NOT NULL REFERENCES relations(id),
    observation_id INTEGER NOT NULL REFERENCES observations(id),
    data_json TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY, relation_id INTEGER NOT NULL REFERENCES relations(id),
    decision TEXT NOT NULL CHECK(decision IN ('accepted','rejected','ambiguous')),
    reason TEXT NOT NULL, actor TEXT NOT NULL, reviewed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS http_calls (
    id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(id),
    task_id INTEGER NOT NULL REFERENCES tasks(id), url TEXT NOT NULL, reserved_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS host_limits (
    host TEXT PRIMARY KEY, last_start REAL NOT NULL, delay_seconds REAL NOT NULL DEFAULT 1.05
);
CREATE TABLE IF NOT EXISTS aliases (
    id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id),
    observation_id INTEGER NOT NULL REFERENCES observations(id),
    url TEXT NOT NULL, destination TEXT NOT NULL, status INTEGER NOT NULL,
    UNIQUE(observation_id, url, destination)
);
CREATE INDEX IF NOT EXISTS tasks_pending ON tasks(batch_id,state,priority,id);
CREATE INDEX IF NOT EXISTS task_edges_task ON task_edges(task_id);
CREATE TABLE IF NOT EXISTS extraction_history (
    id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES observations(id),
    extractor_version TEXT NOT NULL, analyzed_at TEXT NOT NULL, extraction_json TEXT NOT NULL,
    UNIQUE(observation_id,extractor_version)
);
CREATE TABLE IF NOT EXISTS claim_assessments (
    id INTEGER PRIMARY KEY, claim_id INTEGER NOT NULL REFERENCES claims(id),
    analysis_id INTEGER NOT NULL REFERENCES extraction_history(id), state TEXT NOT NULL,
    reason TEXT NOT NULL, assessed_at TEXT NOT NULL, UNIQUE(claim_id,analysis_id)
);
CREATE TABLE IF NOT EXISTS technical_analyses (
    id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES observations(id),
    analyzer_version TEXT NOT NULL, analyzed_at TEXT NOT NULL, result_json TEXT NOT NULL,
    UNIQUE(observation_id,analyzer_version)
);
CREATE TABLE IF NOT EXISTS site_lists (
    id INTEGER PRIMARY KEY, name TEXT NOT NULL UNIQUE, created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS site_list_members (
    list_id INTEGER NOT NULL REFERENCES site_lists(id),
    site_id INTEGER NOT NULL REFERENCES sites(id), added_at TEXT NOT NULL,
    PRIMARY KEY(list_id,site_id)
);
CREATE TABLE IF NOT EXISTS site_notes (
    id INTEGER PRIMARY KEY, site_id INTEGER NOT NULL REFERENCES sites(id),
    body TEXT NOT NULL, actor TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS site_notes_by_site ON site_notes(site_id,id);
CREATE TABLE IF NOT EXISTS organization_roles (
    organization_id INTEGER NOT NULL REFERENCES organizations(id), role TEXT NOT NULL,
    PRIMARY KEY(organization_id,role)
);
INSERT OR IGNORE INTO organization_roles(organization_id,role) SELECT id,role FROM organizations;
CREATE TABLE IF NOT EXISTS business_targets (
    id INTEGER PRIMARY KEY, batch_id TEXT NOT NULL REFERENCES batches(id),
    site_id INTEGER NOT NULL REFERENCES sites(id),
    organization_id INTEGER NOT NULL REFERENCES organizations(id), UNIQUE(batch_id,site_id)
);
CREATE TABLE IF NOT EXISTS business_assessments (
    id INTEGER PRIMARY KEY, target_id INTEGER NOT NULL REFERENCES business_targets(id),
    observation_id INTEGER NOT NULL REFERENCES observations(id), analyzer_version TEXT NOT NULL,
    analyzed_at TEXT NOT NULL, result_json TEXT NOT NULL,
    UNIQUE(target_id,observation_id,analyzer_version)
);
CREATE TABLE IF NOT EXISTS business_reviews (
    id INTEGER PRIMARY KEY, target_id INTEGER NOT NULL REFERENCES business_targets(id),
    decision TEXT NOT NULL CHECK(decision IN ('accepted','rejected','ambiguous')),
    reason TEXT NOT NULL, actor TEXT NOT NULL, reviewed_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS front_analyses (
    id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES observations(id),
    analyzer_version TEXT NOT NULL, analyzed_at TEXT NOT NULL, result_json TEXT NOT NULL,
    UNIQUE(observation_id,analyzer_version)
);
CREATE TABLE IF NOT EXISTS front_assets (
    id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES observations(id),
    asset_task_id INTEGER NOT NULL REFERENCES tasks(id),
    kind TEXT NOT NULL CHECK(kind IN ('stylesheet','script')),
    source_url TEXT NOT NULL, locator TEXT NOT NULL, url TEXT NOT NULL,
    observed_at TEXT, recorded_at TEXT, facts_json TEXT, result_json TEXT,
    UNIQUE(observation_id,asset_task_id,kind)
);
CREATE INDEX IF NOT EXISTS front_assets_task ON front_assets(asset_task_id);
CREATE TABLE IF NOT EXISTS browser_observations (
    id INTEGER PRIMARY KEY, task_id INTEGER NOT NULL UNIQUE REFERENCES tasks(id),
    observed_at TEXT, recorded_at TEXT NOT NULL, renderer_version TEXT NOT NULL,
    capture_json TEXT NOT NULL, artifacts_expires_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS browser_analyses (
    id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES browser_observations(id),
    analyzer_version TEXT NOT NULL, analyzed_at TEXT NOT NULL, result_json TEXT NOT NULL,
    UNIQUE(observation_id,analyzer_version)
);
CREATE TABLE IF NOT EXISTS path_analyses (
    id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES observations(id),
    analyzer_version TEXT NOT NULL, analyzed_at TEXT NOT NULL, result_json TEXT NOT NULL,
    UNIQUE(observation_id,analyzer_version)
);
CREATE TABLE IF NOT EXISTS source_analyses (
    id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES observations(id),
    analyzer_version TEXT NOT NULL, analyzed_at TEXT NOT NULL, result_json TEXT NOT NULL,
    UNIQUE(observation_id,analyzer_version)
);
CREATE TABLE IF NOT EXISTS link_policy_assessments (
    id INTEGER PRIMARY KEY, observation_id INTEGER NOT NULL REFERENCES observations(id),
    policy_version TEXT NOT NULL, analyzed_at TEXT NOT NULL, result_json TEXT NOT NULL,
    UNIQUE(observation_id,policy_version)
);

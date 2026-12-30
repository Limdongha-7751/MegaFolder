PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS projects(
 id TEXT PRIMARY KEY, name TEXT NOT NULL, goal TEXT NOT NULL, created TEXT NOT NULL,
 rev INTEGER NOT NULL DEFAULT 0, demo TEXT DEFAULT '', draft TEXT DEFAULT '',
 next TEXT DEFAULT '', primary_tool TEXT DEFAULT 'codex', cross_check INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS documents(
 id TEXT PRIMARY KEY, project TEXT NOT NULL REFERENCES projects(id),
 name TEXT NOT NULL, name_key TEXT NOT NULL, UNIQUE(project,name_key)
);
CREATE TABLE IF NOT EXISTS versions(
 id TEXT PRIMARY KEY, doc TEXT NOT NULL REFERENCES documents(id), n INTEGER NOT NULL,
 body TEXT NOT NULL, sha TEXT NOT NULL, source TEXT NOT NULL, created TEXT NOT NULL,
 approved TEXT DEFAULT '', memo TEXT DEFAULT '', discarded TEXT DEFAULT '',
 private INTEGER DEFAULT 0, risk TEXT DEFAULT '', allow_ai INTEGER DEFAULT 0,
 UNIQUE(doc,n)
);
CREATE TRIGGER IF NOT EXISTS protect_body BEFORE UPDATE OF body,sha,n,doc,id,created,source ON versions
BEGIN SELECT RAISE(ABORT,'immutable version'); END;
CREATE TRIGGER IF NOT EXISTS protect_delete BEFORE DELETE ON versions
BEGIN SELECT RAISE(ABORT,'immutable version'); END;
CREATE INDEX IF NOT EXISTS content ON versions(sha);
CREATE TABLE IF NOT EXISTS changes(
 seq INTEGER PRIMARY KEY, project TEXT REFERENCES projects(id), body TEXT, approved TEXT, rev INTEGER
);
CREATE TABLE IF NOT EXISTS history(
 seq INTEGER PRIMARY KEY, project TEXT REFERENCES projects(id), kind TEXT NOT NULL, at TEXT NOT NULL,
 doc TEXT, vid TEXT, note TEXT DEFAULT ''
);
CREATE TABLE IF NOT EXISTS votes(
 seq INTEGER PRIMARY KEY, project TEXT REFERENCES projects(id), basis TEXT NOT NULL,
 key TEXT, payload TEXT, decision TEXT, at TEXT NOT NULL, origin TEXT
);
CREATE TABLE IF NOT EXISTS results(
 seq INTEGER PRIMARY KEY, project TEXT REFERENCES projects(id), rev INTEGER NOT NULL, origin TEXT NOT NULL,
 phase TEXT NOT NULL, basis TEXT, result TEXT, created TEXT, policy TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS selected_result ON results(project,rev,origin,phase);
CREATE TABLE IF NOT EXISTS reviews(
 seq INTEGER PRIMARY KEY, project TEXT REFERENCES projects(id), rev INTEGER NOT NULL,
 origin TEXT NOT NULL, vid TEXT NOT NULL, result_id INTEGER, note TEXT, at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS jobs(
 id TEXT PRIMARY KEY, project TEXT REFERENCES projects(id), rev INTEGER NOT NULL,
 provider TEXT NOT NULL, state TEXT NOT NULL, phase TEXT, code TEXT, created TEXT NOT NULL,
 updated TEXT NOT NULL, elapsed INTEGER DEFAULT 0, requests INTEGER DEFAULT 0,
 secondary INTEGER DEFAULT 0, validation TEXT DEFAULT '', billing TEXT DEFAULT 'unverified'
);
CREATE INDEX IF NOT EXISTS project_jobs ON jobs(project,rev);

CREATE TABLE IF NOT EXISTS model_cache(
 id TEXT PRIMARY KEY, project TEXT REFERENCES projects(id), tool TEXT NOT NULL, phase TEXT NOT NULL,
 result TEXT NOT NULL, generated TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS model_receipts(
 seq INTEGER PRIMARY KEY, job TEXT NOT NULL REFERENCES jobs(id), tool TEXT NOT NULL, phase TEXT NOT NULL,
 cache INTEGER NOT NULL DEFAULT 0, generated TEXT NOT NULL, recorded TEXT NOT NULL
);

-- Open WebUI's SQLite tables in the older layout (whole chat tree in chat.chat JSON), written from the
-- SQLAlchemy models in open-webui v0.6.5 (backend/open_webui/models/*.py). JSON columns are TEXT.
CREATE TABLE "user" (id VARCHAR PRIMARY KEY, name VARCHAR, email VARCHAR, role VARCHAR, profile_image_url TEXT,
    last_active_at BIGINT, updated_at BIGINT, created_at BIGINT, api_key VARCHAR UNIQUE, settings JSON, info JSON,
    oauth_sub TEXT UNIQUE);
CREATE TABLE auth (id VARCHAR PRIMARY KEY, email VARCHAR, password TEXT, active BOOLEAN);
CREATE TABLE chat (id VARCHAR PRIMARY KEY, user_id VARCHAR, title TEXT, chat JSON, created_at BIGINT, updated_at BIGINT,
    share_id TEXT UNIQUE, archived BOOLEAN, pinned BOOLEAN, meta JSON DEFAULT '{}', folder_id TEXT);
CREATE TABLE file (id VARCHAR PRIMARY KEY, user_id VARCHAR, hash TEXT, filename TEXT, path TEXT, data JSON, meta JSON,
    access_control JSON, created_at BIGINT, updated_at BIGINT);
CREATE TABLE memory (id VARCHAR PRIMARY KEY, user_id VARCHAR, content TEXT, updated_at BIGINT, created_at BIGINT);
CREATE TABLE prompt (command VARCHAR PRIMARY KEY, user_id VARCHAR, title TEXT, content TEXT, timestamp BIGINT,
    access_control JSON);
CREATE TABLE model (id TEXT PRIMARY KEY, user_id TEXT, base_model_id TEXT, name TEXT, params JSON, meta JSON,
    access_control JSON, is_active BOOLEAN, updated_at BIGINT, created_at BIGINT);
CREATE TABLE knowledge (id TEXT PRIMARY KEY, user_id TEXT, name TEXT, description TEXT, data JSON, meta JSON,
    access_control JSON, created_at BIGINT, updated_at BIGINT);
CREATE TABLE tool (id VARCHAR PRIMARY KEY, user_id VARCHAR, name TEXT, content TEXT, specs JSON, meta JSON, valves JSON,
    access_control JSON, updated_at BIGINT, created_at BIGINT);
CREATE TABLE function (id VARCHAR PRIMARY KEY, user_id VARCHAR, name TEXT, type TEXT, content TEXT, meta JSON,
    valves JSON, is_active BOOLEAN, is_global BOOLEAN, updated_at BIGINT, created_at BIGINT);
CREATE TABLE folder (id TEXT, parent_id TEXT, user_id TEXT, name TEXT, items JSON, meta JSON, is_expanded BOOLEAN,
    created_at BIGINT, updated_at BIGINT, PRIMARY KEY (id, user_id));
CREATE TABLE tag (id VARCHAR, name VARCHAR, user_id VARCHAR, meta JSON, PRIMARY KEY (id, user_id));
CREATE TABLE config (id INTEGER PRIMARY KEY, data JSON NOT NULL, version INTEGER NOT NULL, created_at DATETIME,
    updated_at DATETIME);

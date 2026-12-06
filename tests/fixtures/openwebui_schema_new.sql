-- Open WebUI's SQLite tables in the newer layout (one chat_message row per message, chat.chat without
-- history, per-key config rows), written from the SQLAlchemy models on open-webui main (Nov 2026,
-- backend/open_webui/models/*.py, after migration 5e7a2c9d4b13). JSON columns are TEXT. Only the
-- tables the reader looks at, plus the ones holding secrets (auth, api_key, oauth_session) to check
-- they're never read.
CREATE TABLE "user" (id VARCHAR PRIMARY KEY, email VARCHAR UNIQUE, username VARCHAR(50), role VARCHAR, name VARCHAR NOT NULL,
    profile_image_url TEXT, profile_banner_image_url TEXT, bio TEXT, gender TEXT, date_of_birth DATE, timezone VARCHAR,
    presence_state VARCHAR, status_emoji VARCHAR, status_message TEXT, status_expires_at BIGINT, info JSON,
    variables JSON, settings JSON, oauth JSON, scim JSON, last_active_at BIGINT, updated_at BIGINT, created_at BIGINT);
CREATE TABLE auth (id VARCHAR PRIMARY KEY, email VARCHAR, password TEXT, active BOOLEAN);
CREATE TABLE api_key (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, key TEXT UNIQUE NOT NULL, data JSON,
    expires_at BIGINT, last_used_at BIGINT, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL);
CREATE TABLE oauth_session (id TEXT PRIMARY KEY, user_id TEXT, provider TEXT, token TEXT, expires_at BIGINT,
    created_at BIGINT, updated_at BIGINT);
CREATE TABLE chat (id VARCHAR PRIMARY KEY, user_id VARCHAR, title TEXT, chat JSON, created_at BIGINT, updated_at BIGINT,
    share_id TEXT UNIQUE, archived BOOLEAN, pinned BOOLEAN, meta JSON DEFAULT '{}', variables JSON, folder_id TEXT,
    tasks JSON, summary TEXT, current_message_id TEXT, last_read_at BIGINT, timer_at BIGINT);
CREATE TABLE chat_message (id TEXT PRIMARY KEY, chat_id TEXT NOT NULL REFERENCES chat(id) ON DELETE CASCADE,
    user_id TEXT, role TEXT NOT NULL, parent_id TEXT, content JSON, output JSON, model_id TEXT, files JSON,
    sources JSON, embeds JSON, meta JSON, done BOOLEAN, status_history JSON, error JSON, usage JSON,
    context_summary TEXT, data JSON, created_at BIGINT, updated_at BIGINT);
CREATE INDEX chat_message_chat_parent_idx ON chat_message (chat_id, parent_id);
CREATE INDEX ix_chat_message_chat_id ON chat_message (chat_id);
CREATE TABLE chat_file (id TEXT PRIMARY KEY, user_id TEXT NOT NULL, chat_id TEXT NOT NULL, message_id TEXT,
    file_id TEXT NOT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL);
CREATE TABLE file (id VARCHAR PRIMARY KEY, user_id VARCHAR, hash TEXT, filename TEXT, path TEXT, data JSON, meta JSON,
    created_at BIGINT, updated_at BIGINT);
CREATE TABLE memory (id VARCHAR PRIMARY KEY, user_id VARCHAR, type VARCHAR DEFAULT 'context', path TEXT, content TEXT,
    meta JSON, updated_at BIGINT, created_at BIGINT);
CREATE TABLE prompt (id TEXT PRIMARY KEY, command VARCHAR UNIQUE, user_id VARCHAR, name TEXT, content TEXT, data JSON,
    meta JSON, tags JSON, is_active BOOLEAN, version_id TEXT, created_at BIGINT, updated_at BIGINT);
CREATE TABLE skill (id VARCHAR PRIMARY KEY, user_id VARCHAR, name TEXT UNIQUE, description TEXT, content TEXT, data JSON,
    version_id TEXT, meta JSON, is_active BOOLEAN, updated_at BIGINT, created_at BIGINT);
CREATE TABLE model (id TEXT PRIMARY KEY, user_id TEXT, base_model_id TEXT, name TEXT, params JSON, meta JSON,
    version_id TEXT, is_active BOOLEAN, updated_at BIGINT, created_at BIGINT);
CREATE TABLE knowledge (id TEXT PRIMARY KEY, user_id TEXT, name TEXT, description TEXT, meta JSON, created_at BIGINT,
    updated_at BIGINT);
CREATE TABLE knowledge_file (id TEXT PRIMARY KEY, knowledge_id TEXT NOT NULL, file_id TEXT NOT NULL, directory_id TEXT,
    user_id TEXT NOT NULL, created_at BIGINT NOT NULL, updated_at BIGINT NOT NULL);
CREATE TABLE tool (id VARCHAR PRIMARY KEY, version_id TEXT, user_id VARCHAR, name TEXT, content TEXT, specs JSON, meta JSON,
    valves JSON, is_active BOOLEAN NOT NULL DEFAULT 1, updated_at BIGINT NOT NULL, created_at BIGINT);
CREATE TABLE function (id VARCHAR PRIMARY KEY, version_id TEXT, user_id VARCHAR, name TEXT NOT NULL, type TEXT NOT NULL,
    content TEXT, meta JSON, valves JSON, is_active BOOLEAN, is_global BOOLEAN, updated_at BIGINT, created_at BIGINT);
CREATE TABLE folder (id TEXT, parent_id TEXT, user_id TEXT, name TEXT, items JSON, meta JSON, data JSON,
    is_expanded BOOLEAN, created_at BIGINT, updated_at BIGINT, PRIMARY KEY (id, user_id));
CREATE TABLE tag (id VARCHAR, name VARCHAR, user_id VARCHAR, meta JSON, PRIMARY KEY (id, user_id));
CREATE TABLE note (id TEXT PRIMARY KEY, user_id TEXT, title TEXT, data JSON, meta JSON, created_at BIGINT, updated_at BIGINT);
CREATE TABLE config (key TEXT PRIMARY KEY, value JSON NOT NULL, updated_at BIGINT);

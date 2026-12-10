//! Lifecycle of the desktop-owned, loopback-only Code service.
//!
//! The child imports an installed Shiel runtime but exposes only Code routes,
//! guarded before the normal handler dispatch by a per-launch bearer secret.
use rand::RngCore;
use serde_json::json;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Mutex};
use std::time::Duration;

const BOOT: &str = r#"
import atexit, hmac, json, os, signal, sys, threading, urllib.parse
import server
token = os.environ.pop('SHIEL_LOCAL_CODE_TOKEN')
class CodeHandler(server.Handler):
    def parse_request(self):
        if not super().parse_request(): return False
        path = urllib.parse.urlsplit(self.path).path
        auth = self.headers.get('Authorization', '')
        if not hmac.compare_digest(auth, 'Bearer ' + token):
            self.send_error(403); return False
        if not (path == '/api/code' or path.startswith('/api/code/')):
            self.send_error(404); return False
        return True
server.codemode.configure(server.CFG, server.STORE, reopen=True)
atexit.register(server.codemode.shutdown)
signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))
srv = server.Server(('127.0.0.1', 0), CodeHandler)
def parent_watch():
    sys.stdin.buffer.read()
    srv.shutdown()
threading.Thread(target=parent_watch, daemon=True).start()
print('SHIEL_CODE_READY ' + str(srv.server_address[1]), flush=True)
try: srv.serve_forever()
finally: server.codemode.shutdown(); srv.server_close()
"#;

struct Running { child: Child, port: u16, token: String, origin: String }

/// Close the child's stdin (its shutdown signal), then kill it if it hasn't exited within 3 s.
fn terminate(mut p: Running) {
    drop(p.child.stdin.take());
    let deadline = std::time::Instant::now() + Duration::from_secs(3);
    while std::time::Instant::now() < deadline { if !matches!(p.child.try_wait(), Ok(None)) { return; } std::thread::sleep(Duration::from_millis(20)); }
    let _=p.child.kill(); let _=p.child.wait();
}
pub struct LocalCodeService { root: PathBuf, running: Mutex<Option<Running>> }

fn private_write(path: &Path, text: &str) -> Result<(), String> {
    use std::io::Write;
    let mut opts = std::fs::OpenOptions::new();
    opts.write(true).create(true).truncate(true);
    #[cfg(unix)] { use std::os::unix::fs::OpenOptionsExt; opts.mode(0o600); }
    let mut f = opts.open(path).map_err(|e| format!("create local Code file: {e}"))?;
    #[cfg(unix)] { use std::os::unix::fs::PermissionsExt; f.set_permissions(std::fs::Permissions::from_mode(0o600)).map_err(|e| e.to_string())?; }
    f.write_all(text.as_bytes()).map_err(|e| e.to_string())
}

impl LocalCodeService {
    pub fn new(root: PathBuf) -> Self { Self { root, running: Mutex::new(None) } }
    /// The running service's port and bearer secret, if it is alive and was started with model
    /// access from `origin` (the configured Shiel server). A service started for another server
    /// is stopped rather than reused, so it never keeps an earlier account's model key.
    pub fn endpoint_for(&self, origin: &str) -> Option<(u16, String)> {
        let mut guard = self.running.lock().ok()?;
        let p = guard.as_mut()?;
        if p.origin != origin {
            let stale = guard.take()?;
            std::thread::spawn(move || terminate(stale));
            return None;
        }
        match p.child.try_wait() { Ok(None) => Some((p.port, p.token.clone())), _ => { *guard = None; None } }
    }
    pub fn start(&self, app_dir: &Path, namespace: &str, origin: &str, model_url: &str, model_key: &str, model_id: &str) -> Result<(u16, String), String> {
        let mut guard = self.running.lock().map_err(|_| "Local Code unavailable")?;
        if let Some(p) = guard.as_mut() {
            if p.origin == origin && matches!(p.child.try_wait(), Ok(None)) { return Ok((p.port,p.token.clone())); }
        }
        if let Some(stale) = guard.take() { terminate(stale); }
        if !app_dir.join("server.py").is_file() { return Err("Install the local Shiel runtime before starting local Code".into()); }
        let python = if cfg!(windows) { app_dir.join("venv/Scripts/python.exe") } else { app_dir.join("venv/bin/python") };
        if !python.is_file() { return Err("The local Shiel runtime has no Python environment; run setup first".into()); }
        // Namespace is a hash generated from the configured server and authenticated account.
        if namespace.len() != 16 || !namespace.bytes().all(|b| b.is_ascii_hexdigit()) { return Err("Invalid local Code account".into()); }
        let root = self.root.join(namespace);
        let config = root.join("config");
        std::fs::create_dir_all(&config).map_err(|e| e.to_string())?;
        #[cfg(unix)] { use std::os::unix::fs::PermissionsExt; for dir in [&self.root, &root, &config] { std::fs::set_permissions(dir, std::fs::Permissions::from_mode(0o700)).map_err(|e|e.to_string())?; } }
        let key_path = config.join("model-key");
        private_write(&key_path, model_key)?;
        let doc = json!({"auth_mode":"local", "listen":"127.0.0.1", "port":0,
            "upstream":"http://127.0.0.1:9", "code_model_api":model_url,
            "code_model_key_path":key_path, "model_id":model_id,
            "code_agents":{"enabled":["qwen-acp"],"default":"qwen-acp"},
            "code_agents_dir":root.join("agents"), "code_home":root.join("qwen-home"),
            "code_containers":root.join("repositories"), "code_worktrees":root.join("worktrees")});
        private_write(&config.join("webui.json"), &doc.to_string())?;
        private_write(&config.join("api-key"), "local-code-unused\n")?;
        let mut bytes = [0u8;32]; rand::thread_rng().fill_bytes(&mut bytes); let token = hex::encode(bytes);
        let mut command = Command::new(python);
        // Per-file overrides from the parent must not redirect the isolated instance into live state.
        for (key, _) in std::env::vars_os() { let s = key.to_string_lossy(); if s.starts_with("SHIEL_") || s.starts_with("QWEN4_") { command.env_remove(key); } }
        #[cfg(test)] { command.env("HOME", &root); command.env("USERPROFILE", &root); }
        let mut child = command.arg("-u").arg("-c").arg(BOOT).current_dir(app_dir)
            .env("SHIEL_CONFIG_DIR", &config).env("SHIEL_DATA_DIR", root.join("data"))
            .env("SHIEL_JOBS_DIR", root.join("jobs")).env("SHIEL_LOCAL_CODE_TOKEN", &token)
            .stdin(Stdio::piped()).stdout(Stdio::piped()).stderr(Stdio::null())
            .spawn().map_err(|e| format!("Could not start local Code: {e}"))?;
        let stdout = child.stdout.take().ok_or("Could not read local Code startup")?;
        let (tx, rx) = mpsc::sync_channel(1);
        std::thread::spawn(move || { let mut sent=false; for line in BufReader::new(stdout).lines() { let Ok(line)=line else {break}; if !sent { if let Some(p)=line.strip_prefix("SHIEL_CODE_READY ").and_then(|x|x.parse::<u16>().ok()) { let _=tx.send(p); sent=true; } } } });
        let port = match rx.recv_timeout(Duration::from_secs(20)) { Ok(p) if p>0 => p, _ => { let _=child.kill(); let _=child.wait(); return Err("Local Code failed to start; check the installed runtime and agent".into()); } };
        *guard = Some(Running { child, port, token:token.clone(), origin: origin.to_string() }); Ok((port,token))
    }
    pub fn stop(&self) { let taken = self.running.lock().ok().and_then(|mut g| g.take()); if let Some(p) = taken { terminate(p); } }
    pub fn stop_if_identity(&self, identity: &str) {
        let taken = self.running.lock().ok().and_then(|mut g| {
            if g.as_ref().map(|p| p.origin.as_str()) == Some(identity) { g.take() } else { None }
        });
        if let Some(p) = taken { terminate(p); }
    }
}
impl Drop for LocalCodeService { fn drop(&mut self) { self.stop(); } }

#[cfg(test)]
mod tests {
    use super::*;
    #[tokio::test]
    async fn isolated_child_requires_bearer_and_only_serves_code() {
        let app = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("../..");
        let py = if cfg!(windows) { app.join("venv/Scripts/python.exe") } else { app.join("venv/bin/python") };
        if !py.exists() { return; } // Installed Python runtime is optional on build machines.
        let temp = tempfile::tempdir().unwrap();
        let svc = LocalCodeService::new(temp.path().join("local"));
        let namespace = "0123456789abcdef";
        let (port, token) = svc.start(&app, namespace, "account-session", "http://127.0.0.1:9/v1", "test-only", "test-model").unwrap();
        let client = reqwest::Client::new();
        let code = format!("http://127.0.0.1:{port}/api/code/status");
        assert_eq!(client.get(&code).send().await.unwrap().status(), 403);
        assert_eq!(client.get(&code).bearer_auth("wrong").send().await.unwrap().status(), 403);
        assert_eq!(client.get(format!("http://127.0.0.1:{port}/api/internal/image/reclaim")).bearer_auth(&token).send().await.unwrap().status(), 404);
        let response = client.get(&code).bearer_auth(&token).header("Sec-Fetch-Site", "same-origin").send().await.unwrap();
        assert!(response.status().is_success(), "{}", response.status());
        assert!(temp.path().join("local").join(namespace).join("data").exists());
        #[cfg(unix)] { use std::os::unix::fs::PermissionsExt; assert_eq!(std::fs::metadata(temp.path().join("local").join(namespace).join("config/model-key")).unwrap().permissions().mode() & 0o777, 0o600); }
        assert!(svc.endpoint_for("account-session").is_some());
        // Another configured server never reuses this service or its model key.
        assert!(svc.endpoint_for("https://other.example").is_none());
        assert!(svc.endpoint_for("account-session").is_none());
        let other_namespace = "abcdef0123456789";
        let (other_port, other_token) = svc.start(&app, other_namespace, "other-account-session", "http://127.0.0.1:9/v1", "other-test-key", "test-model").unwrap();
        svc.stop_if_identity("account-session");
        assert!(svc.endpoint_for("other-account-session").is_some());
        assert_eq!(client.get(format!("http://127.0.0.1:{other_port}/api/code/status")).bearer_auth(other_token).header("Sec-Fetch-Site", "same-origin").send().await.unwrap().status(), 200);
        assert!(temp.path().join("local").join(other_namespace).join("data").exists());
        assert_ne!(std::fs::read(temp.path().join("local").join(namespace).join("config/model-key")).unwrap(),
                   std::fs::read(temp.path().join("local").join(other_namespace).join("config/model-key")).unwrap());
        svc.stop();
    }

    #[test]
    fn account_and_session_changes_do_not_share_local_service_identity() {
        let mut cfg = crate::config::DesktopConfig::default();
        cfg.server_url = "https://shiel.example".into();
        assert!(cfg.local_code_identity().is_none());
        cfg.account_email = Some("alice@example.com".into());
        cfg.cookie_header = Some("session=one".into());
        let alice = cfg.local_code_identity().unwrap();
        cfg.cookie_header = Some("session=two".into());
        let refreshed = cfg.local_code_identity().unwrap();
        assert_eq!(alice.0, refreshed.0);
        assert_ne!(alice.1, refreshed.1);
        cfg.account_email = Some("bob@example.com".into());
        let bob = cfg.local_code_identity().unwrap();
        assert_ne!(alice.0, bob.0);
        assert_ne!(refreshed.1, bob.1);
    }
}

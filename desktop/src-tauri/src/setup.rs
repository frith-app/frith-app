use serde::Serialize;
use std::io::{BufRead, BufReader};
use std::path::{Path, PathBuf};
use std::process::{Child, Command, Stdio};
use std::sync::{Arc, Mutex, RwLock};

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
#[serde(rename_all = "snake_case")]
pub enum SetupPhase {
    Idle,
    Bootstrapping,
    Starting,
    Ready,
    Error,
}

#[derive(Debug, Clone, Serialize)]
pub struct SetupSnapshot {
    pub phase: SetupPhase,
    pub message: String,
    pub error: Option<String>,
    pub ready: bool,
    pub port: Option<u16>,
    pub logs: Vec<String>,
}

impl Default for SetupSnapshot {
    fn default() -> Self {
        Self {
            phase: SetupPhase::Idle,
            message: String::new(),
            error: None,
            ready: false,
            port: None,
            logs: Vec::new(),
        }
    }
}

struct ActiveProcess {
    port: u16,
    token: String,
    child: Child,
}

/// Manages bootstrapping Frith's Python runtime (via `install.sh --bootstrap-only` / `install.ps1 -BootstrapOnly`)
/// and running `setup_server.py --port 0 --json-ready` as a managed child process behind Tauri's loopback gateway.
pub struct SetupManager {
    resource_dir: Option<PathBuf>,
    snapshot: RwLock<SetupSnapshot>,
    active: Mutex<Option<ActiveProcess>>,
}

impl SetupManager {
    pub fn new(resource_dir: Option<PathBuf>) -> Arc<Self> {
        Arc::new(Self {
            resource_dir,
            snapshot: RwLock::new(SetupSnapshot::default()),
            active: Mutex::new(None),
        })
    }

    pub fn snapshot(&self) -> SetupSnapshot {
        self.snapshot.read().map(|g| g.clone()).unwrap_or_default()
    }

    /// Return `(port, token)` if `setup_server.py` is currently alive and ready.
    pub fn endpoint(&self) -> Option<(u16, String)> {
        let mut guard = self.active.lock().ok()?;
        let proc = guard.as_mut()?;
        match proc.child.try_wait() {
            Ok(Some(_)) => {
                *guard = None;
                self.set_state(SetupPhase::Idle, "Setup server exited.", None, None);
                None
            }
            Ok(None) | Err(_) => Some((proc.port, proc.token.clone())),
        }
    }

    fn set_state(&self, phase: SetupPhase, message: impl Into<String>, error: Option<String>, port: Option<u16>) {
        if let Ok(mut s) = self.snapshot.write() {
            s.ready = phase == SetupPhase::Ready && port.is_some();
            s.phase = phase;
            s.message = message.into();
            s.error = error;
            s.port = port;
        }
    }

    fn push_log(&self, line: impl Into<String>) {
        let text = line.into();
        if text.trim().is_empty() {
            return;
        }
        if let Ok(mut s) = self.snapshot.write() {
            s.logs.push(text);
            if s.logs.len() > 80 {
                let drop_n = s.logs.len() - 80;
                s.logs.drain(0..drop_n);
            }
        }
    }

    pub fn stop(&self) {
        if let Ok(mut guard) = self.active.lock() {
            if let Some(mut proc) = guard.take() {
                let _ = proc.child.kill();
                let _ = proc.child.wait();
            }
        }
        self.set_state(SetupPhase::Idle, "", None, None);
    }

    /// Start bootstrapping (if needed) and launch `setup_server.py` in the background.
    /// Idempotent: if already bootstrapping/starting/ready, returns current snapshot immediately.
    pub fn launch(self: &Arc<Self>) -> SetupSnapshot {
        if self.endpoint().is_some() {
            return self.snapshot();
        }
        {
            let cur = self.snapshot();
            if cur.phase == SetupPhase::Bootstrapping || cur.phase == SetupPhase::Starting {
                return cur;
            }
        }
        if let Ok(mut s) = self.snapshot.write() {
            s.logs.clear();
            s.error = None;
            s.port = None;
            s.ready = false;
            s.phase = SetupPhase::Bootstrapping;
            s.message = "Checking Frith runtime on this computer…".into();
        }

        let mgr = Arc::clone(self);
        std::thread::spawn(move || {
            if let Err(err) = mgr.run_bootstrap_and_spawn() {
                mgr.push_log(format!("error: {err}"));
                mgr.set_state(SetupPhase::Error, "Setup could not start.", Some(err), None);
            }
        });

        self.snapshot()
    }

    fn default_install_dir() -> PathBuf {
        if let Ok(over) = std::env::var("FRITH_APP_DIR") {
            if !over.trim().is_empty() {
                return PathBuf::from(over);
            }
        }
        #[cfg(target_os = "windows")]
        {
            dirs::data_local_dir()
                .unwrap_or_else(|| PathBuf::from("."))
                .join("Frith")
                .join("app")
        }
        #[cfg(not(target_os = "windows"))]
        {
            dirs::home_dir()
                .unwrap_or_else(|| PathBuf::from("."))
                .join(".local")
                .join("share")
                .join("frith-app")
        }
    }

    fn resolve_existing_app_dir(&self) -> Option<PathBuf> {
        let mut candidates = Vec::new();
        if let Ok(over) = std::env::var("FRITH_APP_DIR") {
            if !over.trim().is_empty() {
                candidates.push(PathBuf::from(over));
            }
        }
        // Development repo root (when running `npm run dev` from desktop/)
        let dev_root = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..");
        candidates.push(dev_root);
        // Standard user install dir
        candidates.push(Self::default_install_dir());

        for dir in candidates {
            if dir.join("setup_server.py").is_file() && dir.join("server.py").is_file() {
                return Some(dir);
            }
        }
        None
    }

    fn resolve_bootstrap_script(&self) -> Option<PathBuf> {
        let script_name = if cfg!(target_os = "windows") {
            "install.ps1"
        } else {
            "install.sh"
        };
        let mut dirs_to_check = Vec::new();
        if let Some(ref res) = self.resource_dir {
            dirs_to_check.push(res.clone());
        }
        dirs_to_check.push(PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join(".."));
        dirs_to_check.push(Self::default_install_dir());
        for d in dirs_to_check {
            let cand = d.join(script_name);
            if cand.is_file() {
                return Some(cand);
            }
        }
        None
    }

    fn venv_python(app_dir: &Path) -> Option<PathBuf> {
        let rels = if cfg!(target_os = "windows") {
            ["venv\\Scripts\\python.exe", ".venv\\Scripts\\python.exe"]
        } else {
            ["venv/bin/python", ".venv/bin/python"]
        };
        for rel in rels {
            let p = app_dir.join(rel);
            if p.is_file() {
                return Some(p);
            }
        }
        None
    }

    fn system_python() -> Option<PathBuf> {
        let names: &[&str] = if cfg!(target_os = "windows") {
            &["python", "python3"]
        } else {
            &["python3", "python3.12", "python3.11"]
        };
        for name in names {
            if let Ok(out) = Command::new(name)
                .args(["-c", "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)"])
                .stdout(Stdio::null())
                .stderr(Stdio::null())
                .status()
            {
                if out.success() {
                    return Some(PathBuf::from(name));
                }
            }
        }
        None
    }

    fn run_bootstrap_and_spawn(&self) -> Result<(), String> {
        let mut app_dir = self.resolve_existing_app_dir();
        let needs_bootstrap = match &app_dir {
            Some(d) => Self::venv_python(d).is_none(),
            None => true,
        };

        if needs_bootstrap {
            let target_dir = app_dir.clone().unwrap_or_else(Self::default_install_dir);
            if let Some(script) = self.resolve_bootstrap_script() {
                self.set_state(
                    SetupPhase::Bootstrapping,
                    "Preparing Frith's Python environment (no admin needed)…",
                    None,
                    None,
                );
                self.push_log(format!("Running bootstrap: {}", script.display()));
                self.run_bootstrap_script(&script, &target_dir)?;
                app_dir = self.resolve_existing_app_dir().or(Some(target_dir));
            } else if app_dir.is_none() {
                return Err(
                    "Frith bootstrap script was not found. Re-download Frith Desktop or run install.sh first."
                        .into(),
                );
            }
        }

        let app_dir = app_dir.ok_or_else(|| "Frith app directory was not found after bootstrap.".to_string())?;
        let py = Self::venv_python(&app_dir)
            .or_else(Self::system_python)
            .ok_or_else(|| "Python 3.11+ was not found after bootstrap.".to_string())?;
        let script = app_dir.join("setup_server.py");
        if !script.is_file() {
            return Err(format!("setup_server.py not found in {}", app_dir.display()));
        }

        self.set_state(SetupPhase::Starting, "Inspecting your hardware…", None, None);
        self.push_log(format!("Starting {} -I {}", py.display(), script.display()));

        let mut cmd = Command::new(&py);
        cmd.arg("-I")
            .arg(&script)
            .args(["--listen", "127.0.0.1", "--port", "0", "--json-ready"])
            .current_dir(&app_dir)
            .stdout(Stdio::piped())
            .stderr(Stdio::piped());

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("Failed to start setup_server.py: {e}"))?;

        let stdout = child
            .stdout
            .take()
            .ok_or_else(|| "Could not capture setup_server.py stdout.".to_string())?;
        let mut reader = BufReader::new(stdout);
        let mut line = String::new();
        reader
            .read_line(&mut line)
            .map_err(|e| format!("Failed reading setup server startup: {e}"))?;

        let parsed: serde_json::Value = serde_json::from_str(line.trim()).map_err(|e| {
            let _ = child.kill();
            format!("Setup server did not report ready ({e}): {}", line.trim())
        })?;
        let port = parsed
            .get("port")
            .and_then(|v| v.as_u64())
            .and_then(|p| u16::try_from(p).ok())
            .ok_or_else(|| "Setup server returned no port.".to_string())?;
        let token = parsed
            .get("token")
            .and_then(|v| v.as_str())
            .filter(|s| !s.is_empty())
            .ok_or_else(|| "Setup server returned no token.".to_string())?
            .to_string();

        if let Ok(mut guard) = self.active.lock() {
            if let Some(mut prev) = guard.take() {
                let _ = prev.child.kill();
                let _ = prev.child.wait();
            }
            *guard = Some(ActiveProcess { port, token, child });
        }

        self.push_log(format!("Setup wizard ready on 127.0.0.1:{port}"));
        self.set_state(SetupPhase::Ready, "Setup wizard is ready.", None, Some(port));
        Ok(())
    }

    fn run_bootstrap_script(&self, script: &Path, target_dir: &Path) -> Result<(), String> {
        let mut cmd = if cfg!(target_os = "windows") {
            let mut c = Command::new("powershell");
            c.args(["-NoProfile", "-ExecutionPolicy", "Bypass", "-File"])
                .arg(script)
                .args(["-BootstrapOnly", "-AppDir"])
                .arg(target_dir);
            c
        } else {
            let mut c = Command::new("bash");
            c.arg(script)
                .arg("--bootstrap-only")
                .arg("--app-dir")
                .arg(target_dir);
            c
        };
        cmd.stdout(Stdio::piped()).stderr(Stdio::piped());

        let mut child = cmd
            .spawn()
            .map_err(|e| format!("Could not launch bootstrap script: {e}"))?;
        if let Some(stdout) = child.stdout.take() {
            let reader = BufReader::new(stdout);
            for line in reader.lines().map_while(Result::ok) {
                let clean = strip_ansi(&line);
                if let Some(msg) = clean.strip_prefix("==>") {
                    self.set_state(SetupPhase::Bootstrapping, msg.trim(), None, None);
                }
                self.push_log(clean);
            }
        }
        let status = child
            .wait()
            .map_err(|e| format!("Waiting for bootstrap script failed: {e}"))?;
        if !status.success() {
            return Err(format!("Bootstrap exited with status {status}"));
        }
        Ok(())
    }
}

impl Drop for SetupManager {
    fn drop(&mut self) {
        self.stop();
    }
}

fn strip_ansi(s: &str) -> String {
    let mut out = String::with_capacity(s.len());
    let mut chars = s.chars().peekable();
    while let Some(c) = chars.next() {
        if c == '\x1b' && chars.peek() == Some(&'[') {
            chars.next();
            for nc in chars.by_ref() {
                if ('@'..='~').contains(&nc) {
                    break;
                }
            }
        } else {
            out.push(c);
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn strip_ansi_removes_color_codes() {
        assert_eq!(strip_ansi("\x1b[1m==>\x1b[0m Installing uv"), "==> Installing uv");
        assert_eq!(strip_ansi("plain text"), "plain text");
    }

    #[test]
    fn setup_manager_starts_idle_and_finds_dev_repo() {
        let mgr = SetupManager::new(None);
        let snap = mgr.snapshot();
        assert_eq!(snap.phase, SetupPhase::Idle);
        assert!(!snap.ready);
        assert!(mgr.endpoint().is_none());
        // In this workspace, dev repo root has setup_server.py and install.sh
        assert!(mgr.resolve_existing_app_dir().is_some());
        assert!(mgr.resolve_bootstrap_script().is_some());
    }
}

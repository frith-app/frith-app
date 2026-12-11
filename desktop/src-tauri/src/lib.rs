pub mod config;
pub mod db;
pub mod gateway;
pub mod local_code;
pub mod model_credentials;
pub mod setup;
pub mod state;
pub mod sync;
pub mod terminal;

use crate::state::AppState;
use crate::sync::{probe_server, ProbeOutcome};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
use tauri::ipc::CapabilityBuilder;
use tauri::menu::{Menu, MenuItem, PredefinedMenuItem};
use tauri::tray::{MouseButton, MouseButtonState, TrayIconBuilder, TrayIconEvent};
use tauri::{AppHandle, Manager, WebviewUrl, WebviewWindowBuilder, WindowEvent};
use tauri_plugin_global_shortcut::{GlobalShortcutExt, ShortcutState};

fn resolve_static_dir(app: &AppHandle) -> PathBuf {
    if let Ok(res_dir) = app.path().resource_dir() {
        let bundled = res_dir.join("static");
        if bundled.join("index.html").is_file() {
            return bundled;
        }
    }
    // Development fallback: repo root static/
    let manifest_dir = PathBuf::from(env!("CARGO_MANIFEST_DIR"));
    let dev_static = manifest_dir.join("..").join("..").join("static");
    if dev_static.join("index.html").is_file() {
        return dev_static;
    }
    PathBuf::from("static")
}

/// Not connected to any Shiel server yet (first run): the Welcome screen's main action is
/// "Set up this computer". Start the stdlib-only wizard server in the background now so that click
/// lands on a ready wizard. Cheap and idle-safe: one Python process listening on loopback, no
/// downloads (the runtime bootstrap only starts on the user's click), and nothing when the app is
/// already configured. Opt out with SHIEL_DESKTOP_NO_PREWARM=1.
pub fn should_prewarm_setup(cfg: &crate::config::DesktopConfig) -> bool {
    cfg.server_url.trim().is_empty()
        && std::env::var("SHIEL_DESKTOP_NO_PREWARM")
            .map(|v| v.trim().is_empty() || v == "0")
            .unwrap_or(true)
}

fn maybe_prewarm_setup(state: Arc<AppState>) {
    if !should_prewarm_setup(&state.current_config()) {
        return;
    }
    tauri::async_runtime::spawn(async move {
        // Let the first window paint before spawning Python.
        tokio::time::sleep(Duration::from_millis(400)).await;
        if should_prewarm_setup(&state.current_config()) {
            state.setup.prewarm();
        }
    });
}

/// Grants the loopback gateway origin on the `main` window only the minimal Tauri window IPC
/// needed by Tauri's built-in `data-tauri-drag-region` handler (window dragging + titlebar
/// double-click maximize/restore). Scoped dynamically to the exact bound loopback port because
/// `gateway::start_server` may fall back to an ephemeral port.
pub fn gateway_drag_capability(port: u16) -> CapabilityBuilder {
    CapabilityBuilder::new("gateway-drag")
        .window("main")
        .local(false)
        .remote(format!("http://127.0.0.1:{port}/*"))
        .permission("core:window:allow-start-dragging")
        .permission("core:window:allow-internal-toggle-maximize")
}

fn focus_main_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let _ = win.unminimize();
        let _ = win.show();
        let _ = win.set_focus();
    }
}

fn toggle_main_window(app: &AppHandle) {
    if let Some(win) = app.get_webview_window("main") {
        let visible = win.is_visible().unwrap_or(false);
        let focused = win.is_focused().unwrap_or(false);
        if visible && focused {
            let _ = win.hide();
        } else {
            let _ = win.unminimize();
            let _ = win.show();
            let _ = win.set_focus();
        }
    }
}

/// Opens a native WebviewWindow to complete Cloudflare Access (or remote SSO) login,
/// extracts the resulting HttpOnly cookies via Tauri's WKHTTPCookieStore / WebKitGTK bridge,
/// persists them to DesktopConfig, and triggers an immediate background sync.
pub fn open_auth_window(state: Arc<AppState>, server_url: &str) -> Result<(), String> {
    let app = state
        .app_handle()
        .ok_or_else(|| "Desktop shell not ready.".to_string())?;
    let parsed = url::Url::parse(server_url).map_err(|e| format!("invalid server URL: {e}"))?;

    if let Some(existing) = app.get_webview_window("auth") {
        let _ = existing.show();
        let _ = existing.set_focus();
        return Ok(());
    }

    let auth_win = WebviewWindowBuilder::new(&app, "auth", WebviewUrl::External(parsed.clone()))
        .title("Sign in to Shiel")
        .inner_size(520.0, 680.0)
        .center()
        .resizable(true)
        .build()
        .map_err(|e| format!("open sign-in window: {e}"))?;

    let app_clone = app.clone();
    let target_url = parsed.clone();
    let server_origin = parsed.origin().ascii_serialization();
    tauri::async_runtime::spawn(async move {
        let mut ticks = 0u32;
        while ticks < 300 {
            tokio::time::sleep(Duration::from_millis(800)).await;
            ticks += 1;
            let Some(win) = app_clone.get_webview_window("auth") else {
                break;
            };
            let Ok(cookies) = win.cookies_for_url(target_url.clone()) else {
                continue;
            };
            if cookies.is_empty() {
                continue;
            }
            let cookie_header = cookies
                .iter()
                .map(|c| format!("{}={}", c.name(), c.value()))
                .collect::<Vec<_>>()
                .join("; ");

            // Verify whether these cookies now authenticate /api/config
            if let ProbeOutcome::Online {
                config,
                email,
                model_name,
            } = probe_server(&state.http, &server_origin, Some(&cookie_header)).await
            {
                let _ = state.update_config(|c| {
                    c.server_url = server_origin.clone();
                    c.account_email = email.clone();
                    c.cookie_header = Some(cookie_header.clone());
                });
                state.current_db().set_kv("config", &config);
                if let Ok(mut rt) = state.runtime.write() {
                    rt.connected = true;
                    rt.auth_required = false;
                    rt.last_error = None;
                    rt.model_name = model_name;
                }
                state.trigger_sync();
                let _ = win.close();
                if let Some(main_win) = app_clone.get_webview_window("main") {
                    let _ = main_win.eval("window.ShielDesktop?.onSignedIn?.()");
                    let _ = main_win.set_focus();
                }
                break;
            }
        }
        let _ = auth_win;
    });

    Ok(())
}

fn setup_tray(app: &AppHandle, state: Arc<AppState>) -> tauri::Result<()> {
    let show = MenuItem::with_id(app, "show", "Open Shiel", true, None::<&str>)?;
    let new_chat = MenuItem::with_id(app, "new_chat", "New Chat", true, Some("CmdOrCtrl+N"))?;
    let search = MenuItem::with_id(app, "search", "Search History", true, Some("CmdOrCtrl+K"))?;
    let sync_now = MenuItem::with_id(app, "sync", "Sync Now", true, None::<&str>)?;
    let setup_wizard = MenuItem::with_id(app, "setup", "Setup Wizard…", true, None::<&str>)?;
    let sep = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Shiel", true, Some("CmdOrCtrl+Q"))?;

    let menu = Menu::with_items(app, &[&show, &new_chat, &search, &sync_now, &setup_wizard, &sep, &quit])?;

    let mut builder = TrayIconBuilder::with_id("shiel-tray")
        .menu(&menu)
        .tooltip("Shiel — Private AI Workspace")
        .show_menu_on_left_click(false)
        .on_menu_event(move |app, event| match event.id().as_ref() {
            "show" => focus_main_window(app),
            "new_chat" => {
                focus_main_window(app);
                if let Some(win) = app.get_webview_window("main") {
                    let _ = win.eval("document.getElementById('newChatTop')?.click()");
                }
            }
            "search" => {
                focus_main_window(app);
                if let Some(win) = app.get_webview_window("main") {
                    let _ = win.eval("window.ShielDesktop?.openSearch?.()");
                }
            }
            "sync" => {
                state.trigger_sync();
            }
            "setup" => {
                focus_main_window(app);
                if let Some(win) = app.get_webview_window("main") {
                    let _ = win.eval("window.ShielDesktop?.openSetup?.()");
                }
            }
            "quit" => {
                state.setup.stop();
                app.exit(0);
            }
            _ => {}
        })
        .on_tray_icon_event(|tray, event| {
            if let TrayIconEvent::Click {
                button: MouseButton::Left,
                button_state: MouseButtonState::Up,
                ..
            } = event
            {
                focus_main_window(tray.app_handle());
            }
        });

    if let Some(icon) = app.default_window_icon() {
        builder = builder.icon(icon.clone());
    }
    let _ = builder.build(app)?;
    Ok(())
}

/// WebKitGTK environment workarounds for machines where its default renderer shows a blank or
/// white window: NVIDIA's proprietary driver and virtual machines without 3D (a missing render
/// node means software GL). Returns the variables to set, skipping any the user already set and
/// everything when `SHIEL_WEBKIT_NO_WORKAROUNDS` is set. DMA-BUF is always off (small cost);
/// accelerated compositing only when there is no GPU render node, since that is slow with a GPU.
#[cfg_attr(not(target_os = "linux"), allow(dead_code))]
pub fn webkit_env_workarounds(
    has_render_node: bool,
    is_set: impl Fn(&str) -> bool,
) -> Vec<(&'static str, &'static str)> {
    if is_set("SHIEL_WEBKIT_NO_WORKAROUNDS") {
        return Vec::new();
    }
    let mut out = Vec::new();
    if !is_set("WEBKIT_DISABLE_DMABUF_RENDERER") {
        out.push(("WEBKIT_DISABLE_DMABUF_RENDERER", "1"));
    }
    if !has_render_node && !is_set("WEBKIT_DISABLE_COMPOSITING_MODE") {
        out.push(("WEBKIT_DISABLE_COMPOSITING_MODE", "1"));
    }
    out
}

/// Must run before the first webview is created (WebKitGTK reads these at process start-up).
#[cfg(target_os = "linux")]
fn apply_linux_webkit_workarounds() {
    let has_render_node = std::fs::read_dir("/dev/dri")
        .map(|rd| {
            rd.filter_map(Result::ok)
                .any(|e| e.file_name().to_string_lossy().starts_with("renderD"))
        })
        .unwrap_or(false);
    for (k, v) in webkit_env_workarounds(has_render_node, |k| std::env::var_os(k).is_some()) {
        std::env::set_var(k, v);
    }
}

fn app_context() -> tauri::Context {
    tauri::generate_context!()
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let _ = tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::from_default_env())
        .try_init();

    #[cfg(target_os = "linux")]
    apply_linux_webkit_workarounds();

    tauri::Builder::default()
        .plugin(tauri_plugin_notification::init())
        .plugin(tauri_plugin_opener::init())
        .plugin(
            tauri_plugin_global_shortcut::Builder::new()
                .with_handler(|app, _shortcut, event| {
                    if event.state() == ShortcutState::Pressed {
                        toggle_main_window(app);
                    }
                })
                .build(),
        )
        .setup(|app| {
            let data_dir = app
                .path()
                .app_data_dir()
                .unwrap_or_else(|_| dirs::data_local_dir().unwrap_or_else(|| PathBuf::from(".")).join("Shiel"));
            let static_dir = resolve_static_dir(app.handle());
            let resource_dir = app.path().resource_dir().ok();

            let state = AppState::with_resource_dir(data_dir, static_dir, resource_dir)
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
            state.set_app_handle(app.handle().clone());

            // Register global quick-toggle shortcut (best effort; never fatal if taken by another app)
            let _ = app.global_shortcut().register("CmdOrCtrl+Shift+Space");

            // Linux: the tray library can panic when no indicator host is running; the app must
            // still open (it has no hide-to-tray there, so a missing tray costs nothing).
            #[cfg(target_os = "linux")]
            {
                let (h, st) = (app.handle().clone(), state.clone());
                if std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| setup_tray(&h, st))).is_err() {
                    tracing::warn!("system tray unavailable; continuing without it");
                }
            }
            #[cfg(not(target_os = "linux"))]
            let _ = setup_tray(app.handle(), state.clone());

            let state_for_server = state.clone();
            let app_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                match gateway::start_server(state_for_server.clone()).await {
                    Ok(port) => {
                        if let Err(e) = app_handle.add_capability(gateway_drag_capability(port)) {
                            tracing::warn!("Failed to register gateway drag capability: {e}");
                        }
                        sync::spawn_background_loops(state_for_server.clone());
                        let boot_url = format!(
                            "http://127.0.0.1:{port}/?_ft={}",
                            state_for_server.auth_token
                        );
                        if let Some(win) = app_handle.get_webview_window("main") {
                            if let Ok(parsed) = url::Url::parse(&boot_url) {
                                let _ = win.navigate(parsed);
                            }
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                        maybe_prewarm_setup(state_for_server.clone());
                    }
                    Err(e) => {
                        tracing::error!("Failed to start local gateway: {e}");
                        // Don't leave the user with an invisible app: show a plain message on the boot page.
                        if let Some(win) = app_handle.get_webview_window("main") {
                            let _ = win.eval(
                                "document.body.textContent=\"Shiel couldn't start. Quit Shiel and open it again. If this keeps happening, restart your computer.\";document.body.style.padding='24px';document.body.style.textAlign='center'",
                            );
                            let _ = win.show();
                            let _ = win.set_focus();
                        }
                    }
                }
            });

            // Keep app running in tray when main window is closed on macOS so sync & notifications continue
            if let Some(main_win) = app.get_webview_window("main") {
                let win_clone = main_win.clone();
                main_win.on_window_event(move |event| {
                    if let WindowEvent::CloseRequested { api, .. } = event {
                        #[cfg(target_os = "macos")]
                        {
                            api.prevent_close();
                            let _ = win_clone.hide();
                        }
                        #[cfg(not(target_os = "macos"))]
                        {
                            let _ = (&api, &win_clone);
                        }
                    }
                });
            }

            Ok(())
        })
        .build(app_context())
        .expect("error while building Shiel Desktop")
        .run(|app, event| {
            // macOS: clicking the Dock icon while the window is hidden should bring it back.
            #[cfg(target_os = "macos")]
            if let tauri::RunEvent::Reopen { .. } = event {
                focus_main_window(app);
            }
            #[cfg(not(target_os = "macos"))]
            let _ = (app, event);
        });
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn webkit_workarounds_respect_user_env_and_gpu() {
        let none = |_: &str| false;
        // GPU present: only DMA-BUF is turned off.
        assert_eq!(webkit_env_workarounds(true, none), vec![("WEBKIT_DISABLE_DMABUF_RENDERER", "1")]);
        // No render node (VM / software GL): compositing goes off too.
        assert_eq!(webkit_env_workarounds(false, none).len(), 2);
        // A variable the user set is never overridden.
        let set_dmabuf = |k: &str| k == "WEBKIT_DISABLE_DMABUF_RENDERER";
        assert_eq!(
            webkit_env_workarounds(false, set_dmabuf),
            vec![("WEBKIT_DISABLE_COMPOSITING_MODE", "1")]
        );
        // Opt-out wins over everything.
        assert!(webkit_env_workarounds(false, |k| k == "SHIEL_WEBKIT_NO_WORKAROUNDS").is_empty());
    }

    #[test]
    fn prewarm_only_when_unconfigured() {
        if std::env::var("SHIEL_DESKTOP_NO_PREWARM").map(|v| !v.trim().is_empty() && v != "0").unwrap_or(false) {
            return;
        }
        let mut cfg = crate::config::DesktopConfig::default();
        assert!(should_prewarm_setup(&cfg));
        cfg.server_url = "http://127.0.0.1:8090".into();
        assert!(!should_prewarm_setup(&cfg));
    }

    #[test]
    fn gateway_drag_capability_allows_only_drag_and_maximize_on_main_gateway_origin() {
        use tauri::ipc::Origin;

        let mut ctx = app_context();
        let auth = ctx.runtime_authority_mut();

        // Local boot splash (`tauri://localhost`) has drag + maximize via default.json.
        assert!(auth
            .resolve_access("plugin:window|start_dragging", "main", "main", &Origin::Local)
            .is_some());
        assert!(auth
            .resolve_access(
                "plugin:window|internal_toggle_maximize",
                "main",
                "main",
                &Origin::Local
            )
            .is_some());

        let gateway_root = Origin::Remote {
            url: url::Url::parse("http://127.0.0.1:18490/").unwrap(),
        };
        let gateway_setup = Origin::Remote {
            url: url::Url::parse("http://127.0.0.1:18490/setup?embedded=1").unwrap(),
        };
        let wrong_port = Origin::Remote {
            url: url::Url::parse("http://127.0.0.1:18491/").unwrap(),
        };
        let external = Origin::Remote {
            url: url::Url::parse("https://example.com/").unwrap(),
        };

        // Before adding the runtime capability, the loopback gateway cannot call window drag IPC.
        assert!(auth
            .resolve_access("plugin:window|start_dragging", "main", "main", &gateway_root)
            .is_none());

        auth.add_capability(gateway_drag_capability(18490))
            .expect("add gateway drag capability");

        // Exact gateway origin on `main` can drag and double-click maximize on both `/` and `/setup`.
        for origin in [&gateway_root, &gateway_setup] {
            assert!(auth
                .resolve_access("plugin:window|start_dragging", "main", "main", origin)
                .is_some());
            assert!(auth
                .resolve_access(
                    "plugin:window|internal_toggle_maximize",
                    "main",
                    "main",
                    origin
                )
                .is_some());
        }

        // Different port, external origins, other windows, and unrelated commands stay denied.
        assert!(auth
            .resolve_access("plugin:window|start_dragging", "main", "main", &wrong_port)
            .is_none());
        assert!(auth
            .resolve_access("plugin:window|start_dragging", "main", "main", &external)
            .is_none());
        assert!(auth
            .resolve_access("plugin:window|start_dragging", "auth", "auth", &gateway_root)
            .is_none());
        assert!(auth
            .resolve_access("plugin:opener|open_url", "main", "main", &gateway_root)
            .is_none());
    }
}

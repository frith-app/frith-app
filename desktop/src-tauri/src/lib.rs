pub mod config;
pub mod db;
pub mod gateway;
pub mod setup;
pub mod state;
pub mod sync;

use crate::state::AppState;
use crate::sync::{probe_server, ProbeOutcome};
use std::path::PathBuf;
use std::sync::Arc;
use std::time::Duration;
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

/// Not connected to any Frith server yet (first run): the Welcome screen's main action is
/// "Set up this computer". Start the stdlib-only wizard server in the background now so that click
/// lands on a ready wizard. Cheap and idle-safe: one Python process listening on loopback, no
/// downloads (the runtime bootstrap only starts on the user's click), and nothing when the app is
/// already configured. Opt out with FRITH_DESKTOP_NO_PREWARM=1.
pub fn should_prewarm_setup(cfg: &crate::config::DesktopConfig) -> bool {
    cfg.server_url.trim().is_empty()
        && std::env::var("FRITH_DESKTOP_NO_PREWARM")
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
        .title("Sign in to Frith")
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
                    let _ = main_win.eval("window.FrithDesktop?.onSignedIn?.()");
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
    let show = MenuItem::with_id(app, "show", "Open Frith", true, None::<&str>)?;
    let new_chat = MenuItem::with_id(app, "new_chat", "New Chat", true, Some("CmdOrCtrl+N"))?;
    let search = MenuItem::with_id(app, "search", "Search History", true, Some("CmdOrCtrl+K"))?;
    let sync_now = MenuItem::with_id(app, "sync", "Sync Now", true, None::<&str>)?;
    let setup_wizard = MenuItem::with_id(app, "setup", "Setup Wizard…", true, None::<&str>)?;
    let sep = PredefinedMenuItem::separator(app)?;
    let quit = MenuItem::with_id(app, "quit", "Quit Frith", true, Some("CmdOrCtrl+Q"))?;

    let menu = Menu::with_items(app, &[&show, &new_chat, &search, &sync_now, &setup_wizard, &sep, &quit])?;

    let mut builder = TrayIconBuilder::with_id("frith-tray")
        .menu(&menu)
        .tooltip("Frith — Private AI Workspace")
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
                    let _ = win.eval("window.FrithDesktop?.openSearch?.()");
                }
            }
            "sync" => {
                state.trigger_sync();
            }
            "setup" => {
                focus_main_window(app);
                if let Some(win) = app.get_webview_window("main") {
                    let _ = win.eval("window.FrithDesktop?.openSetup?.()");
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

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let _ = tracing_subscriber::fmt()
        .with_env_filter(tracing_subscriber::EnvFilter::from_default_env())
        .try_init();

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
                .unwrap_or_else(|_| dirs::data_local_dir().unwrap_or_else(|| PathBuf::from(".")).join("Frith"));
            let static_dir = resolve_static_dir(app.handle());
            let resource_dir = app.path().resource_dir().ok();

            let state = AppState::with_resource_dir(data_dir, static_dir, resource_dir)
                .map_err(|e| std::io::Error::new(std::io::ErrorKind::Other, e))?;
            state.set_app_handle(app.handle().clone());

            // Register global quick-toggle shortcut (best effort; never fatal if taken by another app)
            let _ = app.global_shortcut().register("CmdOrCtrl+Shift+Space");

            let _ = setup_tray(app.handle(), state.clone());

            let state_for_server = state.clone();
            let app_handle = app.handle().clone();
            tauri::async_runtime::spawn(async move {
                match gateway::start_server(state_for_server.clone()).await {
                    Ok(port) => {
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
        .run(tauri::generate_context!())
        .expect("error while running Frith Desktop");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn prewarm_only_when_unconfigured() {
        if std::env::var("FRITH_DESKTOP_NO_PREWARM").map(|v| !v.trim().is_empty() && v != "0").unwrap_or(false) {
            return;
        }
        let mut cfg = crate::config::DesktopConfig::default();
        assert!(should_prewarm_setup(&cfg));
        cfg.server_url = "http://127.0.0.1:8090".into();
        assert!(!should_prewarm_setup(&cfg));
    }
}

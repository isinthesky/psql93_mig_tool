#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

mod archive;
mod domain;
mod job;
mod license;
mod schema;
mod session;
mod store;
mod transfer;

#[cfg(test)]
mod postgres_tests;

use domain::{Endpoint, Profile, Scope, Secret};
use job::Progress;
use license::License;
use session::{Overview, Scan, Session, Shared, message};
use tauri::{
    AppHandle, Manager, State,
    menu::{Menu, MenuItem},
    tray::TrayIconBuilder,
};
use tauri_plugin_dialog::DialogExt;

type Reply<T> = Result<T, String>;

#[tauri::command]
fn overview(session: State<Shared>) -> Reply<Overview> {
    session.lock().unwrap().overview().map_err(message)
}

#[tauri::command]
fn progress(session: State<Shared>) -> Option<Progress> {
    session.lock().unwrap().progress()
}

#[tauri::command]
fn stop(session: State<Shared>) {
    session.lock().unwrap().stop();
}

#[tauri::command]
fn register(session: State<Shared>, key: String) -> Reply<License> {
    let mut state = session.lock().unwrap();
    state.license = license::register(&key).map_err(message)?;
    Ok(state.license.clone())
}

#[tauri::command]
fn save_profile(session: State<Shared>, profile: Profile) -> Reply<()> {
    let state = session.lock().unwrap();
    state.require_license().map_err(message)?;
    state.store.save_profile(&profile).map_err(message)
}

#[tauri::command]
fn delete_profile(session: State<Shared>, name: String) -> Reply<()> {
    session
        .lock()
        .unwrap()
        .store
        .delete_profile(&name)
        .map_err(message)
}

async fn background<T: Send + 'static>(
    work: impl FnOnce() -> anyhow::Result<T> + Send + 'static,
) -> Reply<T> {
    tauri::async_runtime::spawn_blocking(work)
        .await
        .map_err(|_| "백그라운드 작업이 중단되었습니다.".to_owned())?
        .map_err(message)
}

#[tauri::command]
async fn choose_folder(app: AppHandle) -> Reply<Option<std::path::PathBuf>> {
    background(move || {
        let path = app.dialog().file().blocking_pick_folder();
        Ok(path.map(|p| p.into_path()).transpose()?)
    })
    .await
}

#[tauri::command]
async fn test_connection(endpoint: Endpoint, password: String) -> Reply<String> {
    background(move || transfer::test(&endpoint, &password)).await
}

#[tauri::command]
async fn scan(
    session: State<'_, Shared>,
    profile: Profile,
    scope: Scope,
    secret: Secret,
) -> Reply<Scan> {
    let state = session.inner().clone();
    background(move || Session::scan(state, profile, scope, secret)).await
}

#[tauri::command]
fn start(
    session: State<Shared>,
    id: String,
    selected: Vec<String>,
    secret: Secret,
) -> Reply<String> {
    Session::launch(session.inner().clone(), &id, Some(selected), secret).map_err(message)
}

#[tauri::command]
fn resume(session: State<Shared>, id: String, secret: Secret) -> Reply<String> {
    Session::launch(session.inner().clone(), &id, None, secret).map_err(message)
}

fn show(app: &AppHandle) {
    if let Some(window) = app.get_webview_window("main") {
        let _ = window.show();
        let _ = window.unminimize();
        let _ = window.set_focus();
    }
}

fn tray(app: &AppHandle) -> tauri::Result<()> {
    let open = MenuItem::with_id(app, "open", "창 열기", true, None::<&str>)?;
    let hide = MenuItem::with_id(app, "hide", "창 숨기기", true, None::<&str>)?;
    let quit = MenuItem::with_id(app, "quit", "종료", true, None::<&str>)?;
    let menu = Menu::with_items(app, &[&open, &hide, &quit])?;
    TrayIconBuilder::new()
        .icon(app.default_window_icon().unwrap().clone())
        .tooltip("DB Migration Tool")
        .menu(&menu)
        .on_menu_event(|app, event| match event.id.as_ref() {
            "open" => show(app),
            "hide" => {
                if let Some(window) = app.get_webview_window("main") {
                    let _ = window.hide();
                }
            }
            "quit" => app.exit(0),
            _ => {}
        })
        .build(app)?;
    Ok(())
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| show(app)))
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            if let Some(window) = app.get_webview_window("main") {
                let package = app.package_info();
                window.set_title(&format!("{} v{}", package.name, package.version))?;
            }
            let directory = app.path().app_data_dir()?;
            std::fs::create_dir_all(&directory)?;
            let store = store::Store::open(&directory.join("migration-v1.sqlite"))?;
            app.manage(Session::new(store, license::check()));
            if tray(app.handle()).is_err() {
                app.dialog()
                    .message("트레이를 사용할 수 없습니다. 창에서 작업을 계속하세요.")
                    .show(|_| {});
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![
            overview,
            progress,
            stop,
            register,
            save_profile,
            delete_profile,
            choose_folder,
            test_connection,
            scan,
            start,
            resume
        ])
        .on_window_event(|window, event| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = event {
                api.prevent_close();
                window.app_handle().exit(0);
            }
        })
        .build(tauri::generate_context!())
        .expect("DB Migration Tool 초기화 실패");
    app.run(|app, event| {
        if let tauri::RunEvent::ExitRequested { api, .. } = event
            && app.state::<Shared>().lock().unwrap().progress().is_some()
        {
            api.prevent_exit();
            show(app);
            app.dialog()
                .message("진행 중인 작업이 있습니다. 화면에서 중지한 후 종료하세요.")
                .show(|_| {});
        }
    });
}

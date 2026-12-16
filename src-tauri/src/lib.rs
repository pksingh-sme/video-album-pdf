use std::fs::{self, OpenOptions};
use std::net::{SocketAddr, TcpStream};
use std::path::PathBuf;
use std::process::{Child, Command};
use std::sync::Mutex;
use std::time::Duration;

use tauri::{Manager, RunEvent};

struct BackendProcess(Mutex<Option<Child>>);

fn project_root() -> PathBuf {
    PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..")
}

fn data_dir() -> PathBuf {
    if let Ok(value) = std::env::var("VIDEOALBUM_DATA") {
        if !value.trim().is_empty() {
            return PathBuf::from(value);
        }
    }
    PathBuf::from(r"D:\VideoAlbumData")
}

fn backend_already_running() -> bool {
    let address: SocketAddr = "127.0.0.1:8765".parse().expect("loopback address");
    TcpStream::connect_timeout(&address, Duration::from_millis(250)).is_ok()
}

fn spawn_backend() -> Option<Child> {
    if backend_already_running() {
        return None;
    }
    let root = project_root();
    let python = root.join("backend").join(".venv").join("Scripts").join("python.exe");
    if !python.is_file() {
        eprintln!("Python virtualenv is missing at {}", python.display());
        return None;
    }
    let data = data_dir();
    fs::create_dir_all(&data).ok()?;
    let log_file = OpenOptions::new()
        .create(true)
        .append(true)
        .open(data.join("backend.log"))
        .ok()?;
    let stderr = log_file.try_clone().ok()?;
    let mut command = Command::new(python);
    command
        .args([
            "-m",
            "uvicorn",
            "app.main:app",
            "--host",
            "127.0.0.1",
            "--port",
            "8765",
        ])
        .current_dir(root.join("backend"))
        .env("VIDEOALBUM_DATA", &data)
        .stdout(log_file)
        .stderr(stderr);
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        command.creation_flags(0x0800_0000);
    }
    match command.spawn() {
        Ok(child) => Some(child),
        Err(error) => {
            eprintln!("Could not start the library engine: {error}");
            None
        }
    }
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    tauri::Builder::default()
        .plugin(tauri_plugin_opener::init())
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            app.manage(BackendProcess(Mutex::new(spawn_backend())));
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while running the video album")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                if let Some(state) = app.try_state::<BackendProcess>() {
                    if let Some(mut child) = state.0.lock().expect("backend lock").take() {
                        let _ = child.kill();
                        let _ = child.wait();
                    }
                }
            }
        });
}

// ARGUS desktop shell.
//
// Starts the bundled local service on a free loopback port with a fresh one-time token, waits for its
// "ready" line, then opens one window on that origin. The window is the service's own page, so the
// service's Content-Security-Policy, Host/Origin checks and token rule apply unchanged. Closing the
// app stops the service, which holds everything in memory unless a session was explicitly saved.
//
// STATUS: not yet compiled by the project. It needs a Windows build (scripts\Build.ps1 or the
// "windows" GitHub workflow) and a manual check of camera/microphone permission in WebView2.
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader};
use std::net::TcpListener;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use tauri::{Manager, RunEvent, WebviewUrl, WebviewWindowBuilder};

struct Service(Mutex<Option<Child>>);

fn token() -> Result<String, Box<dyn std::error::Error>> {
    let mut bytes = [0u8; 32];
    getrandom::getrandom(&mut bytes).map_err(|e| format!("no secure random source: {e}"))?;
    Ok(bytes.iter().map(|b| format!("{b:02x}")).collect())
}

fn main() {
    let app = tauri::Builder::default()
        .manage(Service(Mutex::new(None)))
        .setup(|app| {
            let port = TcpListener::bind("127.0.0.1:0")?.local_addr()?.port();
            let token = token()?;
            let resources = app.path().resource_dir()?;
            let exe = resources.join("service").join(if cfg!(windows) { "argus-service.exe" } else { "argus-service" });
            let mut cmd = Command::new(&exe);
            cmd.arg("--port").arg(port.to_string()).arg("--no-browser").arg("--ui-dir").arg(resources.join("ui"))
                .env("ARGUS_TOKEN", &token)          // passed in the environment, never on the command line or in a file
                .stdin(Stdio::null()).stdout(Stdio::piped()).stderr(Stdio::null());
            #[cfg(windows)]
            {
                use std::os::windows::process::CommandExt;
                cmd.creation_flags(0x0800_0000);     // CREATE_NO_WINDOW
            }
            let mut child = cmd.spawn().map_err(|e| format!("could not start the ARGUS service at {}: {e}", exe.display()))?;
            let mut line = String::new();
            BufReader::new(child.stdout.take().ok_or("service has no output")?).read_line(&mut line)?;
            if !line.contains("\"ready\"") {
                let _ = child.kill();
                return Err("the ARGUS service did not start".into());
            }
            *app.state::<Service>().0.lock().unwrap() = Some(child);
            let url = format!("http://127.0.0.1:{port}/#token={token}");
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url.parse()?))
                .title("ARGUS")
                .inner_size(1366.0, 800.0)
                .min_inner_size(1024.0, 700.0)
                .build()?;
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building ARGUS");

    app.run(|handle, event| {
        if let RunEvent::Exit = event {
            if let Some(mut child) = handle.state::<Service>().0.lock().unwrap().take() {
                let _ = child.kill();
                let _ = child.wait();
            }
        }
    });
}

mod protocol;

use ava1::gen::ERR_PAIRING_CLOSED;
use ava1::keys::Identity;
use ava1::peers::PeerStore;
use ava1::session::{connect_expecting, Timing};
use ava1::Ava1Error;
use protocol::{key_fingerprint, ProbeError, Result};
use serde_json::json;
use std::io::{self, BufRead, IsTerminal, Write};
use std::net::SocketAddr;
use std::path::Path;
use std::sync::{Arc, Mutex};
use std::{env, fs};
use tokio::time::{timeout, Duration};

const USAGE: &str = concat!(
    "usage: playvault-ava1-probe <check|pair|status> <IP:port> <state-directory> [--json]\n",
    "       playvault-ava1-probe pair <IP:port> <state-directory> [--console-key <hex>] [--stdin-session] [--json]\n",
    "       playvault-ava1-probe identity <state-directory> [--json]\n",
    "       playvault-ava1-probe fs-list <IP:port> <state-directory> <remote-path> [--json]\n",
    "       playvault-ava1-probe fs-read <IP:port> <state-directory> <remote-path> [--max-bytes <N>] [--stream] [--unsafe-read] [--json]\n",
    "       playvault-ava1-probe media-delete <IP:port> <state-directory> <capture-path> --expected-size <bytes> [--json]\n",
    "       playvault-ava1-probe save-snapshot <IP:port> <state-directory> <uid-hex> [--json]"
);

const DEFAULT_MAX_READ_BYTES: usize = 4 * 1024 * 1024;
const HARD_MAX_READ_BYTES: usize = 32 * 1024 * 1024;
const HARD_MAX_STREAM_BYTES: u64 = 16 * 1024 * 1024 * 1024;
const PAIRING_SESSION_WAIT: Duration = Duration::from_secs(58);

fn create_private_dir(path: &Path) -> Result<()> {
    fs::create_dir_all(path).map_err(|e| {
        ProbeError::new(
            "io_error",
            "state_dir_error",
            format!("unable to create state directory: {e}"),
        )
    })?;
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let _ = fs::set_permissions(path, fs::Permissions::from_mode(0o700));
    }
    Ok(())
}

fn parse_console_key(hex_str: &str) -> Result<[u8; 32]> {
    ava1::hex::decode(hex_str.trim())
        .and_then(|bytes| bytes.try_into().ok())
        .ok_or_else(|| {
            ProbeError::new(
                "invalid_input",
                "invalid_console_key",
                "console key must be 64 hexadecimal characters",
            )
        })
}

fn parse_pairing_code(raw: &str) -> Result<u32> {
    let code = raw.trim();
    if code.len() != 6 || !code.as_bytes().iter().all(u8::is_ascii_digit) {
        return Err(ProbeError::new(
            "invalid_input",
            "invalid_code",
            "pairing code must contain exactly six digits",
        ));
    }
    code.parse::<u32>().map_err(|_| {
        ProbeError::new(
            "invalid_input",
            "invalid_code",
            "pairing code must contain exactly six digits",
        )
    })
}

fn load_peers(state: &Path) -> Result<PeerStore> {
    PeerStore::load(&state.join("playvault-peers")).map_err(|e| {
        ProbeError::new(
            "io_error",
            "peers_read_error",
            format!("unable to read peer store: {e}"),
        )
    })
}

fn run_identity(state: &Path) -> Result<serde_json::Value> {
    let key_path = state.join("playvault-identity");
    let peers_path = state.join("playvault-peers");
    let has_identity = key_path.is_file();
    let client_fingerprint = if has_identity {
        let id = Identity::load_or_create(&key_path).map_err(|e| {
            ProbeError::new(
                "identity_mismatch",
                "identity_corrupt",
                format!("saved PlayVault identity could not be loaded: {e}"),
            )
        })?;
        Some(key_fingerprint(&id.public()))
    } else {
        None
    };
    let peers = if peers_path.is_file() {
        load_peers(state)?
    } else {
        PeerStore::in_memory()
    };
    let (paired, peer_fingerprint, peer_name) = match peers.list() {
        [] => (false, None, None),
        [peer] => (
            has_identity,
            Some(key_fingerprint(&peer.key)),
            (!peer.name.is_empty()).then(|| peer.name.clone()),
        ),
        _ => {
            return Err(ProbeError::new(
                "invalid_input",
                "multiple_peers",
                "use a separate state directory for each console",
            ))
        }
    };
    Ok(json!({
        "has_identity": has_identity,
        "paired": paired,
        "client_fingerprint": client_fingerprint,
        "peer_fingerprint": peer_fingerprint,
        "peer_name": peer_name,
    }))
}

#[tokio::main(flavor = "current_thread")]
async fn main() {
    let raw_args: Vec<String> = env::args().skip(1).collect();
    let json_mode = raw_args.iter().any(|a| a == "--json");
    let binary_stdout = matches!(
        raw_args.first().map(String::as_str),
        Some("fs-read" | "save-snapshot")
    );
    if let Err(error) = run(raw_args).await {
        if json_mode {
            let line = json!({ "error": error }).to_string();
            if binary_stdout {
                eprintln!("{line}");
            } else {
                println!("{line}");
            }
        } else {
            eprintln!("error: {error}");
        }
        std::process::exit(1);
    }
}

async fn run(raw_args: Vec<String>) -> Result<()> {
    if matches!(raw_args.as_slice(), [arg] if arg == "--help" || arg == "-h") {
        println!("{USAGE}");
        return Ok(());
    }

    let mut positional: Vec<String> = Vec::new();
    let mut setup_key: Option<[u8; 32]> = None;
    let mut stdin_session = false;
    let mut unsafe_read = false;
    let mut stream_read = false;
    let mut max_bytes = DEFAULT_MAX_READ_BYTES;
    let mut expected_size = None;

    let mut i = 0;
    while i < raw_args.len() {
        match raw_args[i].as_str() {
            "--json" => {
                i += 1;
            }
            "--stdin-session" => {
                stdin_session = true;
                i += 1;
            }
            "--unsafe-read" => {
                unsafe_read = true;
                i += 1;
            }
            "--stream" => {
                stream_read = true;
                i += 1;
            }
            "--console-key" => {
                let Some(hex) = raw_args.get(i + 1) else {
                    return Err(ProbeError::new("invalid_input", "usage", USAGE));
                };
                setup_key = Some(parse_console_key(hex)?);
                i += 2;
            }
            "--max-bytes" => {
                let Some(val) = raw_args.get(i + 1) else {
                    return Err(ProbeError::new("invalid_input", "usage", USAGE));
                };
                let parsed: usize = val.parse().map_err(|_| {
                    ProbeError::new(
                        "invalid_input",
                        "invalid_max_bytes",
                        "max-bytes must be a positive integer",
                    )
                })?;
                if parsed == 0 || parsed as u64 > HARD_MAX_STREAM_BYTES {
                    return Err(ProbeError::new(
                        "invalid_input",
                        "invalid_max_bytes",
                        "max-bytes exceeds the supported transfer limit",
                    ));
                }
                max_bytes = parsed;
                i += 2;
            }
            "--expected-size" => {
                expected_size = raw_args
                    .get(i + 1)
                    .and_then(|val| val.parse::<u64>().ok())
                    .filter(|n| *n > 0);
                if expected_size.is_none() {
                    return Err(ProbeError::new(
                        "invalid_input",
                        "invalid_capture_size",
                        "expected-size must be a positive byte count",
                    ));
                }
                i += 2;
            }
            flag if flag.starts_with("--") => {
                return Err(ProbeError::new("invalid_input", "usage", USAGE));
            }
            arg => {
                positional.push(arg.to_string());
                i += 1;
            }
        }
    }

    let Some(action) = positional.first().map(String::as_str) else {
        return Err(ProbeError::new("invalid_input", "usage", USAGE));
    };
    if (stream_read && action != "fs-read") || (!stream_read && max_bytes > HARD_MAX_READ_BYTES) {
        return Err(ProbeError::new("invalid_input", "usage", USAGE));
    }
    if (action == "media-delete") != expected_size.is_some() {
        return Err(ProbeError::new("invalid_input", "usage", USAGE));
    }

    if action == "identity" {
        if positional.len() != 2 || setup_key.is_some() || stdin_session || unsafe_read {
            return Err(ProbeError::new("invalid_input", "usage", USAGE));
        }
        let info = run_identity(Path::new(&positional[1]))?;
        println!("{info}");
        return Ok(());
    }

    let (addr_str, state_str, remote_path) = match action {
        "check" | "pair" | "status" => {
            if positional.len() != 3 {
                return Err(ProbeError::new("invalid_input", "usage", USAGE));
            }
            if action != "pair" && (setup_key.is_some() || stdin_session) {
                return Err(ProbeError::new("invalid_input", "usage", USAGE));
            }
            if unsafe_read {
                return Err(ProbeError::new("invalid_input", "usage", USAGE));
            }
            (&positional[1], &positional[2], None)
        }
        "fs-list" | "fs-read" | "save-snapshot" | "media-delete" => {
            if positional.len() != 4 || setup_key.is_some() || stdin_session {
                return Err(ProbeError::new("invalid_input", "usage", USAGE));
            }
            if action != "fs-read" && unsafe_read {
                return Err(ProbeError::new("invalid_input", "usage", USAGE));
            }
            (&positional[1], &positional[2], Some(positional[3].as_str()))
        }
        _ => return Err(ProbeError::new("invalid_input", "usage", USAGE)),
    };

    let addr: SocketAddr = addr_str.parse().map_err(|_| {
        ProbeError::new(
            "invalid_address",
            "invalid_address",
            "address must be IP:port",
        )
    })?;

    if action == "pair" && setup_key.is_none() && !stdin_session && !io::stdin().is_terminal() {
        return Err(ProbeError::new(
            "invalid_input",
            "tty_required",
            "pair requires an interactive terminal (or --stdin-session) for the code shown by the console",
        ));
    }

    let state = Path::new(state_str);
    if matches!(action, "check" | "pair") {
        create_private_dir(state)?;
    }
    let peers = load_peers(state)?;
    let requires_paired = matches!(
        action,
        "status" | "fs-list" | "fs-read" | "save-snapshot" | "media-delete"
    );
    let pin = match peers.list() {
        [] if requires_paired => {
            return Err(ProbeError::new(
                "not_paired",
                "not_paired",
                "no paired console; run pair first",
            ))
        }
        [] => None,
        [peer] => Some(peer.key),
        _ => {
            return Err(ProbeError::new(
                "invalid_input",
                "multiple_peers",
                "use a separate state directory for each console",
            ))
        }
    };
    if matches!((pin, setup_key), (Some(saved), Some(given)) if saved != given) {
        return Err(ProbeError::new(
            "identity_mismatch",
            "key_conflict",
            "given console key differs from the saved key",
        ));
    }
    let key_path = state.join("playvault-identity");
    if pin.is_some() && !key_path.is_file() {
        return Err(ProbeError::new(
            "identity_mismatch",
            "identity_missing",
            "the paired identity is missing; use a new state directory or reset pairing",
        ));
    }
    let client = Arc::new(Identity::load_or_create(&key_path).map_err(|e| {
        ProbeError::new(
            "identity_mismatch",
            "identity_corrupt",
            format!("unable to load or create PlayVault identity: {e}"),
        )
    })?);
    let client_fp = key_fingerprint(&client.public());

    let session = connect_expecting(
        &addr.to_string(),
        pin.or(setup_key),
        client,
        Arc::new(Mutex::new(peers)),
        "PlayVault read-only probe",
        Timing::default(),
    )
    .await;

    let mut session = match session {
        Ok(session) => session,
        Err(Ava1Error::Refused {
            code: ERR_PAIRING_CLOSED,
            ..
        }) if action == "check" => {
            println!(
                "{}",
                json!({
                    "admission": "pairing_closed",
                    "paired": false,
                    "pinned": pin.is_some(),
                    "client_fingerprint": client_fp,
                    "peer_fingerprint": pin.map(|k| key_fingerprint(&k)),
                })
            );
            return Ok(());
        }
        Err(error) => return Err(ProbeError::from_ava1(error)),
    };

    match action {
        "check" => {
            let admission = if session.needs_user_pairing() {
                "pairing_required"
            } else if session.pairing_pending() {
                "console_did_not_request_code"
            } else {
                "paired"
            };
            let peer_fp = if admission == "paired" || pin.is_some() {
                Some(key_fingerprint(&session.peer_key()))
            } else {
                None
            };
            let result = json!({
                "admission": admission,
                "paired": admission == "paired",
                "pinned": pin.is_some(),
                "client_fingerprint": client_fp,
                "peer_fingerprint": peer_fp,
            });
            session.close().await;
            println!("{result}");
        }
        "pair" => {
            if session.needs_user_pairing() {
                if stdin_session {
                    println!(
                        "{}",
                        json!({
                            "event": "awaiting_code",
                            "client_fingerprint": client_fp,
                        })
                    );
                    let _ = io::stdout().flush();

                    let read_line = tokio::task::spawn_blocking(|| {
                        let mut line = String::new();
                        let n = io::stdin().lock().read_line(&mut line)?;
                        Ok::<(usize, String), io::Error>((n, line))
                    });
                    let (n, line) = match timeout(PAIRING_SESSION_WAIT, read_line).await {
                        Ok(Ok(Ok(res))) => res,
                        Ok(Ok(Err(_))) | Ok(Err(_)) => {
                            session.close().await;
                            return Err(ProbeError::new(
                                "cancelled",
                                "pairing_cancelled",
                                "pairing input stream closed",
                            ));
                        }
                        Err(_) => {
                            session.close().await;
                            return Err(ProbeError::new(
                                "pairing_required",
                                "pairing_expired",
                                "pairing session timed out before confirmation",
                            ));
                        }
                    };
                    if n == 0 {
                        session.close().await;
                        return Err(ProbeError::new(
                            "cancelled",
                            "pairing_cancelled",
                            "pairing cancelled before code was entered",
                        ));
                    }
                    let parsed = match parse_pairing_code(&line) {
                        Ok(v) => v,
                        Err(e) => {
                            session.close().await;
                            return Err(e);
                        }
                    };
                    match timeout(Duration::from_secs(12), session.confirm_pairing(parsed)).await {
                        Ok(Ok(())) => {}
                        Ok(Err(e)) => {
                            session.close().await;
                            return Err(ProbeError::from_ava1(e));
                        }
                        Err(_) => {
                            session.close().await;
                            return Err(ProbeError::new(
                                "unreachable",
                                "timeout",
                                "timed out waiting for console pairing confirmation",
                            ));
                        }
                    }
                } else {
                    if !io::stdin().is_terminal() {
                        session.close().await;
                        return Err(ProbeError::new(
                            "invalid_input",
                            "tty_required",
                            "the console requires its on-screen code; run pair in an interactive terminal",
                        ));
                    }
                    let code = tokio::task::spawn_blocking(|| {
                        rpassword::prompt_password(
                            "Enter the six-digit code shown by the console: ",
                        )
                    })
                    .await
                    .map_err(|_| {
                        ProbeError::new("io_error", "prompt_error", "unable to read pairing code")
                    })?
                    .map_err(|_| {
                        ProbeError::new("io_error", "prompt_error", "unable to read pairing code")
                    })?;
                    let parsed = parse_pairing_code(&code)?;
                    match timeout(Duration::from_secs(12), session.confirm_pairing(parsed)).await {
                        Ok(Ok(())) => {}
                        Ok(Err(e)) => {
                            session.close().await;
                            return Err(ProbeError::from_ava1(e));
                        }
                        Err(_) => {
                            session.close().await;
                            return Err(ProbeError::new(
                                "unreachable",
                                "timeout",
                                "timed out waiting for console pairing confirmation",
                            ));
                        }
                    }
                }
            } else if session.pairing_pending() {
                if setup_key.is_none() {
                    session.close().await;
                    return Err(ProbeError::new(
                        "pairing_required",
                        "console_did_not_request_code",
                        "the helper did not request a code; provide --console-key with a previously verified console public key",
                    ));
                }
                // The Noise handshake proved possession of the explicitly supplied key.
                session.confirm_trusted()?;
            }
            let peer_fp = key_fingerprint(&session.peer_key());
            session.close().await;
            let result = if stdin_session {
                json!({
                    "event": "paired",
                    "paired": true,
                    "client_fingerprint": client_fp,
                    "peer_fingerprint": peer_fp,
                })
            } else {
                json!({
                    "paired": true,
                    "client_fingerprint": client_fp,
                    "peer_fingerprint": peer_fp,
                })
            };
            println!("{result}");
        }
        "status" => {
            if session.pairing_pending() {
                session.close().await;
                return Err(ProbeError::new(
                    "pairing_required",
                    "not_paired",
                    "console no longer trusts this identity; run pair again",
                ));
            }
            let probe = protocol::read(&session).await?;
            let peer_fp = key_fingerprint(&session.peer_key());
            session.close().await;
            println!(
                "{}",
                json!({
                    "node": probe.node,
                    "activity": probe.activity,
                    "titles": probe.titles,
                    "focus": probe.focus,
                    "save_snapshot_v1": probe.save_snapshot_v1,
                    "client_fingerprint": client_fp,
                    "peer_fingerprint": peer_fp,
                })
            );
        }
        "fs-list" => {
            if session.pairing_pending() {
                session.close().await;
                return Err(ProbeError::new(
                    "pairing_required",
                    "not_paired",
                    "console no longer trusts this identity; run pair again",
                ));
            }
            let path = remote_path.unwrap();
            let entries = protocol::fs_list(&session, path).await?;
            session.close().await;
            println!("{}", json!({ "path": path, "entries": entries }));
        }
        "fs-read" => {
            if session.pairing_pending() {
                session.close().await;
                return Err(ProbeError::new(
                    "pairing_required",
                    "not_paired",
                    "console no longer trusts this identity; run pair again",
                ));
            }
            let path = remote_path.unwrap();
            if stream_read {
                protocol::fs_read_into(
                    &session,
                    path,
                    max_bytes,
                    unsafe_read,
                    &mut io::stdout().lock(),
                )
                .await?;
                session.close().await;
                return Ok(());
            }
            let data = protocol::fs_read(&session, path, max_bytes, unsafe_read).await?;
            session.close().await;
            io::stdout().write_all(&data).map_err(|e| {
                ProbeError::new(
                    "io_error",
                    "stdout_write_error",
                    format!("failed writing file bytes: {e}"),
                )
            })?;
        }
        "save-snapshot" => {
            if session.pairing_pending() {
                session.close().await;
                return Err(ProbeError::new(
                    "pairing_required",
                    "not_paired",
                    "console no longer trusts this identity; run pair again",
                ));
            }
            let result = protocol::save_snapshot(&session, remote_path.unwrap()).await;
            session.close().await;
            io::stdout()
                .write_all(&result?)
                .map_err(ProbeError::from_io)?;
        }
        "media-delete" => {
            if session.pairing_pending() {
                session.close().await;
                return Err(ProbeError::new(
                    "pairing_required",
                    "not_paired",
                    "console no longer trusts this identity; run pair again",
                ));
            }
            let result =
                protocol::delete_capture(&session, remote_path.unwrap(), expected_size.unwrap())
                    .await;
            session.close().await;
            result?;
            println!("{{\"ok\":true}}");
        }
        _ => unreachable!(),
    }
    Ok(())
}

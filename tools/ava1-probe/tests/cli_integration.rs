use ava1::gen::{
    JobRef, JobRun, MgmtText, Status, ERR_PATH, ERR_UNKNOWN_METHOD, METHOD_JOB_RUN,
    METHOD_JOB_STATUS, STATUS_OK,
};
use ava1::keys::Identity;
use ava1::peers::PeerStore;
use ava1::server::{self, Limits, ServerCtx};
use ava1::session::RpcReply;
use ava1::wire::{Message, Reader, Writer};
use serde_json::Value;
use std::io::{BufRead, BufReader, Write};
use std::path::Path;
use std::process::{Command, Stdio};
use std::sync::{Arc, Mutex};
use std::time::{Duration, SystemTime, UNIX_EPOCH};
use tokio::io::AsyncWriteExt;
use tokio::net::TcpListener;
use tokio::sync::oneshot;

const BIN: &str = env!("CARGO_BIN_EXE_playvault-ava1-probe");
const NODE_STATUS: u16 = 4;
const FS_LIST: u16 = 33;
const FS_READ: u16 = 38;
const PROC_FOCUS: u16 = 57;
const ACTIVITY_GET: u16 = 126;
const SAVE_MOUNT: u16 = 145;

fn reply_text(value: Value) -> RpcReply {
    RpcReply {
        status: STATUS_OK,
        body: MgmtText {
            body: value.to_string().into_bytes(),
            more: None,
        }
        .to_bytes()
        .unwrap(),
    }
}

fn temp_state_dir(tag: &str) -> std::path::PathBuf {
    let nanos = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .unwrap()
        .as_nanos();
    let dir = std::env::temp_dir().join(format!(
        "playvault-ava1-cli-{tag}-{}-{nanos}",
        std::process::id()
    ));
    std::fs::create_dir_all(&dir).unwrap();
    dir
}

fn encoded_status() -> Vec<u8> {
    let mut w = Writer::new();
    w.str("12.6.21").unwrap();
    w.str("11.60").unwrap();
    w.u64(42);
    w.u64(100);
    w.u64(10);
    w.u16(0);
    w.u8(0);
    w.u8(1);
    w.u16(0);
    w.u16(0);
    w.u16(0);
    w.buf
}

fn encode_fs_entry(name: &str, kind: u8, size: u64, mtime: u64) -> Vec<u8> {
    let mut w = Writer::new();
    w.str(name).unwrap();
    w.u8(kind);
    w.u64(size);
    w.u16(1);
    w.ext(1, |f| {
        f.u64(mtime);
        Ok(())
    })
    .unwrap();
    w.buf
}

fn encode_fs_list_single(name: &str, kind: u8, size: u64, mtime: u64) -> Vec<u8> {
    let item = encode_fs_entry(name, kind, size, mtime);
    let mut w = Writer::new();
    w.u32((4 + item.len()) as u32);
    w.u32(item.len() as u32);
    w.fixed(&item);
    w.u32(1);
    w.u8(0);
    w.u16(0);
    w.buf
}

fn mock_reply(method: u16, req: &[u8]) -> RpcReply {
    match method {
        NODE_STATUS => RpcReply {
            status: STATUS_OK,
            body: encoded_status(),
        },
        ACTIVITY_GET => RpcReply {
            status: STATUS_OK,
            body: MgmtText {
                body: br#"{"current_title":"PPSA38500","titles":[]}"#.to_vec(),
                more: None,
            }
            .to_bytes()
            .unwrap(),
        },
        PROC_FOCUS => RpcReply {
            status: STATUS_OK,
            body: MgmtText {
                body: br#"{"ok":true,"focus_available":true,"focus_app_id":7,"apps":[{"app_id":7,"title_id":"PPSA38500"}]}"#.to_vec(),
                more: None,
            }
            .to_bytes()
            .unwrap(),
        },
        FS_LIST => {
            let mut r = Reader::new(req);
            let path = r.str().unwrap();
            match path.as_str() {
                "/user/av_contents/photo/PPSA38500" => RpcReply {
                    status: STATUS_OK,
                    body: encode_fs_list_single("shot1.png", 0, 12, 1_760_000_010),
                },
                _ => RpcReply {
                    status: ERR_PATH,
                    body: vec![],
                },
            }
        }
        FS_READ => {
            let mut r = Reader::new(req);
            let path = r.str().unwrap();
            let offset = r.u64().unwrap() as usize;
            let len = r.u32().unwrap() as usize;
            let data: &[u8] = match path.as_str() {
                "/user/av_contents/photo/PPSA38500/shot1.png" => b"\x89PNG\r\n\x1a\nSHOT",
                _ => {
                    return RpcReply {
                        status: ERR_PATH,
                        body: vec![],
                    }
                }
            };
            let end = (offset + len).min(data.len());
            let mut w = Writer::new();
            w.bytes(&data[offset..end]).unwrap();
            w.u8(if end >= data.len() { 1 } else { 0 });
            w.u16(0);
            RpcReply {
                status: STATUS_OK,
                body: w.buf,
            }
        }
        _ => RpcReply {
            status: ERR_UNKNOWN_METHOD,
            body: vec![],
        },
    }
}

fn run_cli(args: &[&str]) -> (bool, String, String) {
    let out = Command::new(BIN).args(args).output().unwrap();
    (
        out.status.success(),
        String::from_utf8_lossy(&out.stdout).to_string(),
        String::from_utf8_lossy(&out.stderr).to_string(),
    )
}

#[tokio::test(flavor = "multi_thread", worker_threads = 2)]
async fn cli_end_to_end_pairing_reconnect_mismatch_and_readonly_fs() {
    let state = temp_state_dir("e2e");
    let state_str = state.to_str().unwrap();

    // 1. Connection refused -> unreachable / connection_refused
    let dead_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let dead_addr = dead_listener.local_addr().unwrap().to_string();
    drop(dead_listener);
    let (ok, stdout, _) = run_cli(&["check", &dead_addr, state_str, "--json"]);
    assert!(!ok);
    let err: Value = serde_json::from_str(stdout.trim()).unwrap();
    assert_eq!(err["error"]["state"], "unreachable");
    assert_eq!(err["error"]["reason"], "connection_refused");

    // 2. Non-AVA1 TCP listener -> protocol_incompatible
    let bogus_listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let bogus_addr = bogus_listener.local_addr().unwrap().to_string();
    let bogus_task = tokio::spawn(async move {
        if let Ok((mut sock, _)) = bogus_listener.accept().await {
            let _ = sock.write_all(b"HTTP/1.1 400 Bad Request\r\n\r\n").await;
        }
    });
    let (ok, stdout, _) = run_cli(&["check", &bogus_addr, state_str, "--json"]);
    assert!(!ok);
    let err: Value = serde_json::from_str(stdout.trim()).unwrap();
    assert_eq!(err["error"]["state"], "protocol_incompatible");
    bogus_task.abort();

    // 3. Real AVA1 mock console: closed pairing -> open pairing -> wrong code -> right code -> status -> fs-list/fs-read
    let console = Identity::generate().unwrap();
    let listener = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let addr = listener.local_addr().unwrap().to_string();
    let code_slot: Arc<Mutex<Option<oneshot::Sender<u32>>>> = Arc::new(Mutex::new(None));
    let code_slot_hook = code_slot.clone();
    let snapshot = Arc::new(Mutex::new((0u8, Vec::<String>::new())));
    let snapshot_rpc = snapshot.clone();
    let cleanup = Arc::new(Mutex::new((None::<[u8; 16]>, false)));
    let cleanup_rpc = cleanup.clone();
    let packed = [b"PVS1".as_slice(), &vec![0xa5; 33 * 1024]].concat();
    let reply_bytes = packed.clone();
    let ctx = Arc::new(
        ServerCtx::new(
            console,
            "PS5-Test",
            PeerStore::in_memory(),
            Box::new(move |method, req| {
                use serde_json::json;
                if method == METHOD_JOB_RUN || method == METHOD_JOB_STATUS {
                    let mut job = cleanup_rpc.lock().unwrap();
                    let (job_id, state) = if method == METHOD_JOB_RUN {
                        let request = JobRun::decode(req).unwrap();
                        assert_eq!(request.op, 1);
                        assert_eq!(serde_json::from_slice::<Value>(&request.args).unwrap(),
                                   json!({"path":"/user/av_contents/photo/PPSA38500/shot1.png"}));
                        job.0 = Some(request.job_id);
                        (request.job_id, 0)
                    } else {
                        let request = JobRef::decode(req).unwrap();
                        assert_eq!(job.0, Some(request.job_id));
                        (request.job_id, if job.1 { 2 } else { 1 })
                    };
                    return RpcReply {status: STATUS_OK, body: Status {job_id, state: Some(state), ..Status::default()}.to_bytes().unwrap()};
                }
                if method != SAVE_MOUNT {
                    return mock_reply(method, req);
                }
                let val: Value = serde_json::from_slice(&MgmtText::decode(req).unwrap().body).unwrap();
                assert!(val.get("image").is_none());
                let op = val["snapshot_op"].as_str().unwrap();
                let mut saved = snapshot_rpc.lock().unwrap();
                saved.1.push(op.to_owned());
                if saved.0 == 0 {
                    return reply_text(json!({"ok":true,"mounted":true,"image":"editor-save"}));
                }
                let token = "8".repeat(32);
                match op {
                    "probe" | "close" => reply_text(json!({"save_snapshot":1,"snapshot_ok":true})),
                    "open" if saved.0 == 2 => reply_text(json!({"save_snapshot":1,"snapshot_ok":false,"err":"game_running"})),
                    "open" => {
                        assert_eq!(val["uid"], "00000007");
                        reply_text(json!({"save_snapshot":1,"snapshot_ok":true,"token":token,"size":reply_bytes.len()}))
                    }
                    "read" => {
                        assert_eq!(val["token"], token);
                        let off = val["offset"].as_u64().unwrap() as usize;
                        let limit = (off + 32768).min(reply_bytes.len());
                        let data = if saved.0 == 3 { String::new() } else { ava1::hex::encode(&reply_bytes[off..limit]) };
                        reply_text(json!({"save_snapshot":1,"snapshot_ok":true,"offset":off,"data":data}))
                    }
                    _ => unreachable!(),
                }
            }),
        )
        .with_limits(Limits {
            notify_every: Duration::ZERO,
            ..Limits::default()
        })
        .with_notify(Box::new(move |req| {
            if let Some(tx) = code_slot_hook.lock().unwrap().take() {
                let _ = tx.send(req.code);
            }
        })),
    );
    let serving = tokio::spawn(server::serve(listener, ctx.clone()));

    let (ok, stdout, _) = run_cli(&["check", &addr, state_str, "--json"]);
    assert!(ok);
    let chk: Value = serde_json::from_str(stdout.trim()).unwrap();
    assert_eq!(chk["admission"], "pairing_closed");

    ctx.open_pairing(Duration::from_secs(30));
    let (ok, stdout, _) = run_cli(&["check", &addr, state_str, "--json"]);
    assert!(ok);
    let chk: Value = serde_json::from_str(stdout.trim()).unwrap();
    assert_eq!(chk["admission"], "pairing_required");

    // Wrong code in --stdin-session must fail and must NEVER leak the code in output.
    let (tx, rx) = oneshot::channel();
    *code_slot.lock().unwrap() = Some(tx);
    let mut child = Command::new(BIN)
        .args(["pair", &addr, state_str, "--stdin-session", "--json"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut reader = BufReader::new(child.stdout.take().unwrap());
    let mut first_line = String::new();
    reader.read_line(&mut first_line).unwrap();
    let ev: Value = serde_json::from_str(first_line.trim()).unwrap();
    assert_eq!(ev["event"], "awaiting_code");
    let real_code = tokio::time::timeout(Duration::from_secs(4), rx)
        .await
        .unwrap()
        .unwrap();
    let wrong_code = format!("{:06}", (real_code + 1) % 1_000_000);
    {
        let mut stdin = child.stdin.take().unwrap();
        writeln!(stdin, "{wrong_code}").unwrap();
    }
    let mut second_line = String::new();
    reader.read_line(&mut second_line).unwrap();
    let status = child.wait().unwrap();
    assert!(!status.success());
    let err: Value = serde_json::from_str(second_line.trim()).unwrap();
    assert_eq!(err["error"]["state"], "pairing_required");
    assert_eq!(err["error"]["reason"], "pairing_code_rejected");
    assert!(!second_line.contains(&wrong_code));
    assert!(!state.join("playvault-peers").exists());

    // Correct code in --stdin-session pins peer, keeps secret private, and never echoes code.
    let (tx, rx) = oneshot::channel();
    *code_slot.lock().unwrap() = Some(tx);
    let mut child = Command::new(BIN)
        .args(["pair", &addr, state_str, "--stdin-session", "--json"])
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .stderr(Stdio::piped())
        .spawn()
        .unwrap();
    let mut reader = BufReader::new(child.stdout.take().unwrap());
    let mut first_line = String::new();
    reader.read_line(&mut first_line).unwrap();
    let ev: Value = serde_json::from_str(first_line.trim()).unwrap();
    assert_eq!(ev["event"], "awaiting_code");
    let real_code = tokio::time::timeout(Duration::from_secs(4), rx)
        .await
        .unwrap()
        .unwrap();
    let code_str = format!("{real_code:06}");
    {
        let mut stdin = child.stdin.take().unwrap();
        writeln!(stdin, "{code_str}").unwrap();
    }
    let mut second_line = String::new();
    reader.read_line(&mut second_line).unwrap();
    let status = child.wait().unwrap();
    assert!(status.success());
    let paired: Value = serde_json::from_str(second_line.trim()).unwrap();
    assert_eq!(paired["event"], "paired");
    assert_eq!(paired["paired"], true);
    assert!(!first_line.contains(&code_str));
    assert!(!second_line.contains(&code_str));

    // Verify private identity permissions and non-leakage.
    let raw_secret = std::fs::read(state.join("playvault-identity")).unwrap();
    assert_eq!(raw_secret.len(), 32);
    let secret_hex = ava1::hex::encode(&raw_secret);
    assert!(!second_line.contains(&secret_hex));
    #[cfg(unix)]
    {
        use std::os::unix::fs::PermissionsExt;
        let id_mode = std::fs::metadata(state.join("playvault-identity"))
            .unwrap()
            .permissions()
            .mode()
            & 0o777;
        assert_eq!(id_mode, 0o600);
        let dir_mode = std::fs::metadata(&state).unwrap().permissions().mode() & 0o777;
        assert_eq!(dir_mode, 0o700);
    }

    // Reconnect: identity, status, fs-list, fs-read.
    let (ok, stdout, _) = run_cli(&["identity", state_str, "--json"]);
    assert!(ok);
    assert!(!stdout.contains(&secret_hex));
    let id_json: Value = serde_json::from_str(stdout.trim()).unwrap();
    assert_eq!(id_json["paired"], true);

    let (ok, stdout, _) = run_cli(&["status", &addr, state_str, "--json"]);
    assert!(ok);
    let st: Value = serde_json::from_str(stdout.trim()).unwrap();
    assert_eq!(st["node"]["helper_version"], "12.6.21");
    assert_eq!(st["activity"]["state"], "game");
    assert_eq!(st["activity"]["title_id"], "PPSA38500");
    assert_eq!(st["save_snapshot_v1"], false);
    let save_args = ["save-snapshot", &addr, state_str, "00000007", "--json"];
    let (ok, _, stderr) = run_cli(&save_args);
    assert!(!ok);
    let err: Value = serde_json::from_str(&stderr).unwrap();
    assert_eq!(err["error"]["reason"], "snapshot_unsupported");
    assert_eq!(snapshot.lock().unwrap().1, ["probe", "open"]);
    *snapshot.lock().unwrap() = (1, Vec::new());
    let (ok, stdout, _) = run_cli(&["status", &addr, state_str, "--json"]);
    assert!(ok);
    assert_eq!(
        serde_json::from_str::<Value>(&stdout).unwrap()["save_snapshot_v1"],
        true
    );
    let out = Command::new(BIN).args(save_args).output().unwrap();
    assert!(out.status.success());
    assert_eq!(out.stdout, packed);
    assert_eq!(
        snapshot.lock().unwrap().1,
        ["probe", "open", "read", "read", "close"]
    );
    for (mode, reason, ops) in [
        (2, "game_running", vec!["open"]),
        (3, "protocol_error", vec!["open", "read", "close"]),
    ] {
        *snapshot.lock().unwrap() = (mode, Vec::new());
        let (ok, stdout, stderr) = run_cli(&save_args);
        assert!(!ok && stdout.is_empty());
        let err: Value = serde_json::from_str(&stderr).unwrap();
        assert_eq!(err["error"]["reason"], reason);
        assert_eq!(snapshot.lock().unwrap().1, ops);
    }

    let (ok, stdout, _) = run_cli(&[
        "fs-list",
        &addr,
        state_str,
        "/user/av_contents/photo/PPSA38500",
        "--json",
    ]);
    assert!(ok);
    let listed: Value = serde_json::from_str(stdout.trim()).unwrap();
    assert_eq!(listed["entries"][0]["name"], "shot1.png");

    let capture = "/user/av_contents/photo/PPSA38500/shot1.png";
    let (ok, output, _) = run_cli(&[
        "media-delete",
        &addr,
        state_str,
        capture,
        "--expected-size",
        "11",
        "--json",
    ]);
    assert!(!ok);
    assert_eq!(
        serde_json::from_str::<Value>(&output).unwrap()["error"]["reason"],
        "capture_changed"
    );
    assert!(cleanup.lock().unwrap().0.is_none());
    let (ok, output, _) = run_cli(&[
        "media-delete",
        &addr,
        state_str,
        "/user/home/photo.png",
        "--expected-size",
        "12",
        "--json",
    ]);
    assert!(!ok);
    assert_eq!(
        serde_json::from_str::<Value>(&output).unwrap()["error"]["reason"],
        "invalid_capture_path"
    );
    assert!(cleanup.lock().unwrap().0.is_none());
    let args = [
        "media-delete",
        &addr,
        state_str,
        capture,
        "--expected-size",
        "12",
        "--json",
    ];
    let (ok, output, _) = run_cli(&args);
    assert!(ok);
    assert_eq!(serde_json::from_str::<Value>(&output).unwrap()["ok"], true);
    cleanup.lock().unwrap().1 = true;
    let (ok, output, _) = run_cli(&args);
    assert!(!ok);
    assert_eq!(
        serde_json::from_str::<Value>(&output).unwrap()["error"]["reason"],
        "capture_delete_failed"
    );

    let read_out = Command::new(BIN)
        .args([
            "fs-read",
            &addr,
            state_str,
            "/user/av_contents/photo/PPSA38500/shot1.png",
            "--json",
        ])
        .output()
        .unwrap();
    assert!(read_out.status.success());
    assert_eq!(read_out.stdout, b"\x89PNG\r\n\x1a\nSHOT");

    let stream_args = [
        "fs-read",
        &addr,
        state_str,
        "/user/av_contents/photo/PPSA38500/shot1.png",
        "--stream",
        "--max-bytes",
    ];
    let stream = Command::new(BIN)
        .args(stream_args)
        .args(["12", "--json"])
        .output()
        .unwrap();
    assert!(stream.status.success());
    assert_eq!(stream.stdout, read_out.stdout);
    let capped = Command::new(BIN)
        .args(stream_args)
        .args(["8", "--json"])
        .output()
        .unwrap();
    assert!(!capped.status.success());
    assert_eq!(capped.stdout, &read_out.stdout[..8]);
    let error: Value = serde_json::from_slice(&capped.stderr).unwrap();
    assert_eq!(error["error"]["reason"], "file_too_large");

    serving.abort();

    // 4. Different console identity at the same address -> identity_mismatch / wrong_peer
    let impostor = Identity::generate().unwrap();
    let listener2 = TcpListener::bind(&addr).await.unwrap();
    let ctx2 = Arc::new(ServerCtx::new(
        impostor,
        "PS5-Impostor",
        PeerStore::in_memory(),
        Box::new(mock_reply),
    ));
    let serving2 = tokio::spawn(server::serve(listener2, ctx2));

    let (ok, stdout, _) = run_cli(&["status", &addr, state_str, "--json"]);
    assert!(!ok);
    let err: Value = serde_json::from_str(stdout.trim()).unwrap();
    assert_eq!(err["error"]["state"], "identity_mismatch");
    assert_eq!(err["error"]["reason"], "wrong_peer");

    serving2.abort();
    let _ = std::fs::remove_dir_all(Path::new(&state));
}

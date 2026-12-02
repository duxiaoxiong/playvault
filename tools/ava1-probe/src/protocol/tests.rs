use super::*;
use ava1::gen::{ERR_PAIRING_CLOSED, ERR_PATH, ERR_UNKNOWN_METHOD};
use ava1::keys::Identity;
use ava1::peers::PeerStore;
use ava1::server::{self, ServerCtx};
use ava1::session::{connect_expecting, RpcReply, Timing};
use ava1::wire::{Message, Reader, Writer};
use ava1::Ava1Error;
use std::io::{Error as IoError, ErrorKind};
use std::sync::{
    atomic::{AtomicUsize, Ordering},
    Arc, Mutex,
};
use tokio::io::AsyncWriteExt;
use tokio::net::TcpListener;
use tokio::sync::oneshot;

fn encoded_status() -> Vec<u8> {
    let mut w = Writer::new();
    w.str("12.6.21").unwrap();
    w.str("test firmware").unwrap();
    w.u64(33); // instance
    w.u64(100); // started
    w.u64(22); // commands
    w.u16(0); // start reason
    w.u8(0);
    w.u8(1);
    w.u16(0);
    w.u16(0);
    w.u16(1);
    w.ext(1, |field| field.str("clean")).unwrap();
    w.buf
}

fn encode_fs_list_reply(entries: &[FsEntryWire], total_scanned: u32, more: bool) -> Vec<u8> {
    let mut w = Writer::new();
    w.records(entries).unwrap();
    w.u32(total_scanned);
    w.u8(if more { 1 } else { 0 });
    w.u16(0);
    w.buf
}

fn encode_fs_read_reply(data: &[u8], eof: bool) -> Vec<u8> {
    let mut w = Writer::new();
    w.bytes(data).unwrap();
    w.u8(if eof { 1 } else { 0 });
    w.u16(0);
    w.buf
}

fn reply(method: u16, req: &[u8]) -> RpcReply {
    match method {
        NODE_STATUS => {
            assert!(req.is_empty());
            RpcReply {
                status: STATUS_OK,
                body: encoded_status(),
            }
        }
        ACTIVITY_GET | PROC_FOCUS => {
            let message = MgmtText::decode(req).unwrap();
            assert!(message.body.is_empty() && message.more.is_none());
            let body = if method == ACTIVITY_GET {
                &br#"{"current_title":"PPSA38500","titles":[]}"#[..]
            } else {
                &br#"{"ok":true,"focus_available":true,"focus_app_id":9,"apps":[{"app_id":9,"title_id":"PPSA38500"}]}"#[..]
            };
            RpcReply {
                status: STATUS_OK,
                body: MgmtText {
                    body: body.to_vec(),
                    more: None,
                }
                .to_bytes()
                .unwrap(),
            }
        }
        FS_LIST => {
            let mut r = Reader::new(req);
            let path = r.str().unwrap();
            let offset = r.u32().unwrap();
            let _limit = r.u16().unwrap();
            let _ext_n = r.u16().unwrap();
            match path.as_str() {
                "/user/home/11521a9f/trophy2/nobackup/data/NPWR38500_00" => {
                    let all = vec![
                        FsEntryWire {
                            name: "TRPTITLE.DAT".into(),
                            kind: 0,
                            size: 16,
                            mtime: 1_760_000_000,
                        },
                        FsEntryWire {
                            name: "extra".into(),
                            kind: 1,
                            size: 0,
                            mtime: 1_760_000_001,
                        },
                    ];
                    let idx = offset as usize;
                    let page = if idx < all.len() {
                        vec![all[idx].clone()]
                    } else {
                        vec![]
                    };
                    let more = idx + page.len() < all.len();
                    RpcReply {
                        status: STATUS_OK,
                        body: encode_fs_list_reply(&page, all.len() as u32, more),
                    }
                }
                "/user/av_contents/photo/PPSA38500" => {
                    let entries = vec![FsEntryWire {
                        name: "shot1.png".into(),
                        kind: 0,
                        size: 12,
                        mtime: 1_760_000_010,
                    }];
                    RpcReply {
                        status: STATUS_OK,
                        body: encode_fs_list_reply(&entries, 1, false),
                    }
                }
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
            let _flags = r.u32().unwrap();
            let _ext_n = r.u16().unwrap();
            let data: &[u8] = match path.as_str() {
                "/user/home/11521a9f/trophy2/nobackup/data/NPWR38500_00/TRPTITLE.DAT" => {
                    b"T2PD_MOCK_BINARY"
                }
                "/user/av_contents/photo/PPSA38500/shot1.png" => b"\x89PNG\r\n\x1a\nSHOT",
                _ => {
                    return RpcReply {
                        status: ERR_PATH,
                        body: vec![],
                    }
                }
            };
            if offset >= data.len() {
                return RpcReply {
                    status: STATUS_OK,
                    body: encode_fs_read_reply(&[], true),
                };
            }
            // Force a 2-chunk transfer to verify chunked fs_read reassembly.
            let chunk_cap = len.min(8);
            let end = (offset + chunk_cap).min(data.len());
            let eof = end >= data.len();
            RpcReply {
                status: STATUS_OK,
                body: encode_fs_read_reply(&data[offset..end], eof),
            }
        }
        _ => RpcReply {
            status: ERR_UNKNOWN_METHOD,
            body: vec![],
        },
    }
}

#[test]
fn incomplete_status_or_activity_does_not_look_idle() {
    let status = encoded_status();
    assert_eq!(decode_status(&status).unwrap().instance_id, 33);
    assert!(decode_status(&status[..status.len() - 1]).is_err());
    assert!(decode_activity(br#"{}"#).is_err());
    assert_eq!(
        decode_activity(br#"{"current_title":"","ok":false}"#)
            .unwrap()
            .0,
        Observation::Unknown
    );
    assert_eq!(
        decode_activity(br#"{"current_title":""}"#).unwrap().0,
        Observation::NoReportedTitle
    );
    assert_eq!(
        decode_focus(br#"{"ok":true,"focus_available":false,"focus_app_id":9,"apps":[{"app_id":9,"title_id":"PPSA38500"}]}"#).unwrap(),
        Observation::Unknown
    );
}

#[test]
fn error_classification_distinguishes_all_required_states() {
    let refused = ProbeError::from_ava1(Ava1Error::Io(IoError::from(ErrorKind::ConnectionRefused)));
    assert_eq!(refused.state, "unreachable");
    assert_eq!(refused.reason, "connection_refused");

    let timeout = ProbeError::from_ava1(Ava1Error::Timeout);
    assert_eq!(timeout.state, "unreachable");
    assert_eq!(timeout.reason, "timeout");

    let closed = ProbeError::from_ava1(Ava1Error::Refused {
        code: ERR_PAIRING_CLOSED,
        message: "closed".into(),
    });
    assert_eq!(closed.state, "pairing_required");
    assert_eq!(closed.reason, "pairing_closed");

    let wrong_peer = ProbeError::from_ava1(Ava1Error::WrongPeer);
    assert_eq!(wrong_peer.state, "identity_mismatch");
    assert_eq!(wrong_peer.reason, "wrong_peer");

    let version = ProbeError::from_ava1(Ava1Error::Version {
        min: 2,
        max: 3,
        ours: 1,
    });
    assert_eq!(version.state, "protocol_incompatible");
    assert_eq!(version.reason, "version_mismatch");
    assert_eq!(version.protocol_min, Some(2));
    assert_eq!(version.protocol_max, Some(3));
    assert_eq!(version.protocol_ours, Some(1));
}

#[tokio::test]
async fn non_ava1_listener_reports_protocol_incompatible() -> std::result::Result<(), Box<dyn Error>>
{
    let listener = TcpListener::bind("127.0.0.1:0").await?;
    let addr = listener.local_addr()?.to_string();
    let bogus = tokio::spawn(async move {
        if let Ok((mut sock, _)) = listener.accept().await {
            let _ = sock.write_all(b"220 Not an AVA1 helper\r\n").await;
        }
    });
    let client = Arc::new(Identity::generate()?);
    let peers = Arc::new(Mutex::new(PeerStore::in_memory()));
    let err = connect_expecting(&addr, None, client, peers, "fixture", Timing::default())
        .await
        .unwrap_err();
    let classified = ProbeError::from_ava1(err);
    assert_eq!(classified.state, "protocol_incompatible");
    bogus.abort();
    Ok(())
}

#[tokio::test]
async fn authenticated_probe_reads_the_console_and_pins_its_identity() -> Result<()> {
    let console = Identity::generate().map_err(ProbeError::from_io)?;
    let console_key = console.public();
    let client = Arc::new(Identity::generate().map_err(ProbeError::from_io)?);
    let client_peers = Arc::new(Mutex::new(PeerStore::in_memory()));
    let listener = TcpListener::bind("127.0.0.1:0")
        .await
        .map_err(ProbeError::from_io)?;
    let addr = listener
        .local_addr()
        .map_err(ProbeError::from_io)?
        .to_string();
    let count = Arc::new(AtomicUsize::new(0));
    let calls = count.clone();
    let (code_tx, code_rx) = oneshot::channel();
    let code_tx = Mutex::new(Some(code_tx));
    let ctx = Arc::new(
        ServerCtx::new(
            console,
            "fixture",
            PeerStore::in_memory(),
            Box::new(move |method, req| {
                calls.fetch_add(1, Ordering::SeqCst);
                reply(method, req)
            }),
        )
        .with_notify(Box::new(move |req| {
            if let Some(tx) = code_tx.lock().unwrap().take() {
                let _ = tx.send(req.code);
            }
        })),
    );
    let serving = tokio::spawn(server::serve(listener, ctx.clone()));
    let connect = |pin| {
        connect_expecting(
            &addr,
            pin,
            client.clone(),
            client_peers.clone(),
            "fixture client",
            Timing::default(),
        )
    };

    assert!(matches!(
        connect(None).await,
        Err(Ava1Error::Refused {
            code: ERR_PAIRING_CLOSED,
            ..
        })
    ));
    ctx.open_pairing(Duration::from_secs(15));
    let mut session = connect(None).await?;
    assert!(session.pairing_pending());
    assert!(matches!(
        session.rpc(NODE_STATUS, &[]).await,
        Err(Ava1Error::NotPaired)
    ));
    assert_eq!(count.load(Ordering::SeqCst), 0);

    let code = tokio::time::timeout(Duration::from_secs(4), code_rx)
        .await
        .map_err(|_| ProbeError::new("unreachable", "timeout", "code channel timed out"))?
        .map_err(|_| ProbeError::new("unreachable", "closed", "code channel closed"))?;
    session.confirm_pairing(code).await?;
    session.close().await;
    assert!(client_peers.lock().unwrap().contains(&console_key));

    let confirmed = connect(Some(console_key)).await?;
    let result = read(&confirmed).await?;
    assert_eq!(result.node.instance_id, 33);
    assert_eq!(result.node.helper_version, "12.6.21");
    assert_eq!(
        result.activity,
        Observation::Game {
            title_id: "PPSA38500".into()
        }
    );
    assert_eq!(result.focus, result.activity);

    // Verify minimal read-only trophy & screenshot reads over fs.list / fs.read.
    let trophy_entries = fs_list(
        &confirmed,
        "/user/home/11521a9f/trophy2/nobackup/data/NPWR38500_00",
    )
    .await?;
    assert_eq!(trophy_entries.len(), 2);
    assert_eq!(trophy_entries[0].name, "TRPTITLE.DAT");
    assert_eq!(trophy_entries[0].kind, "file");
    let trophy_bytes = fs_read(
        &confirmed,
        "/user/home/11521a9f/trophy2/nobackup/data/NPWR38500_00/TRPTITLE.DAT",
        1024,
        false,
    )
    .await?;
    assert_eq!(trophy_bytes, b"T2PD_MOCK_BINARY");

    let shot_entries = fs_list(&confirmed, "/user/av_contents/photo/PPSA38500").await?;
    assert_eq!(shot_entries.len(), 1);
    assert_eq!(shot_entries[0].name, "shot1.png");
    let shot_bytes = fs_read(
        &confirmed,
        "/user/av_contents/photo/PPSA38500/shot1.png",
        1024,
        false,
    )
    .await?;
    assert_eq!(shot_bytes, b"\x89PNG\r\n\x1a\nSHOT");

    // Guardrails: path traversal and size limit must fail cleanly.
    assert_eq!(
        fs_list(&confirmed, "/user/../etc")
            .await
            .unwrap_err()
            .reason,
        "invalid_path"
    );
    assert_eq!(
        fs_read(
            &confirmed,
            "/user/home/11521a9f/trophy2/nobackup/data/NPWR38500_00/TRPTITLE.DAT",
            4,
            false
        )
        .await
        .unwrap_err()
        .reason,
        "file_too_large"
    );

    confirmed.close().await;

    // The console already trusts the client, but this client has no local record
    // of the console. An independently known console key permits a no-code setup.
    let fresh_peers = Arc::new(Mutex::new(PeerStore::in_memory()));
    let mut setup = connect_expecting(
        &addr,
        Some(console_key),
        client.clone(),
        fresh_peers.clone(),
        "fixture client",
        Timing::default(),
    )
    .await?;
    assert!(setup.pairing_pending());
    assert!(!setup.needs_user_pairing());
    assert!(!fresh_peers.lock().unwrap().contains(&console_key));
    setup.confirm_trusted()?;
    setup.close().await;
    assert!(fresh_peers.lock().unwrap().contains(&console_key));

    assert!(matches!(
        connect(Some(
            Identity::generate().map_err(ProbeError::from_io)?.public()
        ))
        .await,
        Err(Ava1Error::WrongPeer)
    ));
    serving.abort();
    Ok(())
}

#[tokio::test]
async fn wrong_pairing_code_is_rejected_without_pinning_peer() -> Result<()> {
    let console = Identity::generate().map_err(ProbeError::from_io)?;
    let console_key = console.public();
    let client = Arc::new(Identity::generate().map_err(ProbeError::from_io)?);
    let client_peers = Arc::new(Mutex::new(PeerStore::in_memory()));
    let listener = TcpListener::bind("127.0.0.1:0")
        .await
        .map_err(ProbeError::from_io)?;
    let addr = listener
        .local_addr()
        .map_err(ProbeError::from_io)?
        .to_string();
    let (code_tx, code_rx) = oneshot::channel();
    let code_tx = Mutex::new(Some(code_tx));
    let ctx = Arc::new(
        ServerCtx::new(console, "fixture", PeerStore::in_memory(), Box::new(reply)).with_notify(
            Box::new(move |req| {
                if let Some(tx) = code_tx.lock().unwrap().take() {
                    let _ = tx.send(req.code);
                }
            }),
        ),
    );
    ctx.open_pairing(Duration::from_secs(15));
    let serving = tokio::spawn(server::serve(listener, ctx.clone()));

    let mut session = connect_expecting(
        &addr,
        None,
        client.clone(),
        client_peers.clone(),
        "fixture client",
        Timing::default(),
    )
    .await?;
    let real_code = tokio::time::timeout(Duration::from_secs(4), code_rx)
        .await
        .map_err(|_| ProbeError::new("unreachable", "timeout", "code channel timed out"))?
        .map_err(|_| ProbeError::new("unreachable", "closed", "code channel closed"))?;
    let wrong_code = (real_code + 1) % 1_000_000;
    let err = session.confirm_pairing(wrong_code).await.unwrap_err();
    let classified = ProbeError::from_ava1(err);
    assert_eq!(classified.state, "pairing_required");
    assert_eq!(classified.reason, "pairing_code_rejected");
    assert!(!classified.detail.contains(&format!("{wrong_code:06}")));
    assert!(!client_peers.lock().unwrap().contains(&console_key));
    session.close().await;
    serving.abort();
    Ok(())
}

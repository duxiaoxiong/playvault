//! Read-only subset of the PS5 helper's public AVA1 application protocol.
//! Schema: phantomptr/ps5upload@1bd941f, protocol/ps5upload-ava1.
use ava1::gen::{
    JobRef, JobRun, MgmtText, Status, ERR_BUSY, ERR_IO, ERR_NOT_PAIRED, ERR_PAIRING_CLOSED,
    ERR_PAIRING_CODE, ERR_PATH, ERR_PROTOCOL, ERR_UNKNOWN_METHOD, ERR_UNSUPPORTED_VERSION,
    METHOD_JOB_RUN, METHOD_JOB_STATUS, STATUS_OK,
};
use ava1::session::Session;
use ava1::wire::{DecodeError, EncodeError, Message, Reader, Writer};
use ava1::Ava1Error;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{error::Error, fmt, io, time::Duration};

pub type Result<T> = std::result::Result<T, ProbeError>;

pub const NODE_STATUS: u16 = 4;
pub const FS_LIST: u16 = 33;
pub const FS_READ: u16 = 38;
pub const PROC_FOCUS: u16 = 57;
pub const ACTIVITY_GET: u16 = 126;
const SAVE_MOUNT: u16 = 145;
const JOB_DELETE: u8 = 1;
const SNAPSHOT_MAX: usize = 16 * 1024 * 1024;
const SNAPSHOT_CHUNK: usize = 32 * 1024;

pub const FS_READ_MAX: u32 = 262_128;
pub const FSR_UNSAFE: u32 = 1;
const FS_LIST_PAGE_LIMIT: u16 = 256;
const FS_LIST_MAX_ENTRIES: usize = 4096;
const RPC_TIMEOUT: Duration = Duration::from_secs(5);
const FS_RPC_TIMEOUT: Duration = Duration::from_secs(15);

#[derive(Debug, Clone, Serialize)]
pub struct ProbeError {
    pub state: &'static str,
    pub reason: &'static str,
    pub detail: String,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub protocol_min: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub protocol_max: Option<u16>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub protocol_ours: Option<u16>,
}

impl ProbeError {
    pub fn new(state: &'static str, reason: &'static str, detail: impl Into<String>) -> Self {
        Self {
            state,
            reason,
            detail: detail.into(),
            protocol_min: None,
            protocol_max: None,
            protocol_ours: None,
        }
    }

    pub fn from_ava1(err: Ava1Error) -> Self {
        match err {
            Ava1Error::Io(e) => Self::from_io(e),
            Ava1Error::Timeout => {
                Self::new("unreachable", "timeout", "timed out waiting for PS5 helper")
            }
            Ava1Error::Closed | Ava1Error::Lost(_) => Self::new(
                "unreachable",
                "connection_closed",
                "connection to PS5 helper closed",
            ),
            Ava1Error::WrongPeer => Self::new(
                "identity_mismatch",
                "wrong_peer",
                "a different console identity answered at this address",
            ),
            Ava1Error::PairingCommitMismatch => Self::new(
                "identity_mismatch",
                "commit_mismatch",
                "pairing commitment did not match the console identity",
            ),
            Ava1Error::NotPaired => Self::new(
                "pairing_required",
                "not_paired",
                "console requires pairing before read-only queries",
            ),
            Ava1Error::Refused {
                code: ERR_PAIRING_CLOSED,
                ..
            } => Self::new(
                "pairing_required",
                "pairing_closed",
                "console pairing is closed; open a pairing window on the trusted helper first",
            ),
            Ava1Error::Refused {
                code: ERR_PAIRING_CODE,
                ..
            } => Self::new(
                "pairing_required",
                "pairing_code_rejected",
                "console rejected the pairing code",
            ),
            Ava1Error::Refused {
                code: ERR_NOT_PAIRED,
                ..
            } => Self::new(
                "pairing_required",
                "not_paired",
                "console no longer trusts this PlayVault identity; run pair again",
            ),
            Ava1Error::Refused {
                code: ERR_UNSUPPORTED_VERSION,
                ..
            } => Self::new(
                "protocol_incompatible",
                "version_mismatch",
                "console rejected AVA1 protocol version",
            ),
            Ava1Error::Refused {
                code: ERR_PROTOCOL, ..
            } => Self::new(
                "protocol_incompatible",
                "protocol_error",
                "console reported an AVA1 protocol error",
            ),
            Ava1Error::Refused {
                code: ERR_UNKNOWN_METHOD,
                ..
            } => Self::new(
                "protocol_incompatible",
                "unsupported_method",
                "PS5 helper does not support the required read-only AVA1 method",
            ),
            Ava1Error::Refused { code: ERR_BUSY, .. } => Self::new(
                "unreachable",
                "busy",
                "PS5 helper is busy; try again shortly",
            ),
            Ava1Error::Refused { code, .. } => Self::new(
                "unreachable",
                "refused",
                format!("AVA1 admission or request was refused (code {code})"),
            ),
            Ava1Error::Version { min, max, ours } => Self {
                state: "protocol_incompatible",
                reason: "version_mismatch",
                detail: format!(
                    "no AVA1 protocol version in common (helper {min}..={max}, PlayVault {ours})"
                ),
                protocol_min: Some(min),
                protocol_max: Some(max),
                protocol_ours: Some(ours),
            },
            Ava1Error::Header(_)
            | Ava1Error::Decode(_)
            | Ava1Error::Encode(_)
            | Ava1Error::Noise(_)
            | Ava1Error::BadTag
            | Ava1Error::Unexpected(_)
            | Ava1Error::WeakKey => Self::new(
                "protocol_incompatible",
                "protocol_error",
                format!("incompatible AVA1 protocol response: {err}"),
            ),
        }
    }

    pub fn from_io(err: io::Error) -> Self {
        match err.kind() {
            io::ErrorKind::ConnectionRefused => Self::new(
                "unreachable",
                "connection_refused",
                "PS5 helper is not listening on this port (connection refused)",
            ),
            io::ErrorKind::TimedOut => Self::new(
                "unreachable",
                "timeout",
                "connection to PS5 helper timed out",
            ),
            io::ErrorKind::ConnectionReset
            | io::ErrorKind::ConnectionAborted
            | io::ErrorKind::BrokenPipe
            | io::ErrorKind::UnexpectedEof => Self::new(
                "unreachable",
                "connection_closed",
                "connection to PS5 helper was closed",
            ),
            kind => Self::new(
                "unreachable",
                "network_error",
                format!("network error talking to PS5 helper ({kind:?})"),
            ),
        }
    }
}

impl fmt::Display for ProbeError {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{}", self.detail)
    }
}

impl Error for ProbeError {}

impl From<Ava1Error> for ProbeError {
    fn from(value: Ava1Error) -> Self {
        Self::from_ava1(value)
    }
}

impl From<DecodeError> for ProbeError {
    fn from(value: DecodeError) -> Self {
        Self::new(
            "protocol_incompatible",
            "protocol_error",
            format!("incompatible AVA1 payload: {value}"),
        )
    }
}

impl From<EncodeError> for ProbeError {
    fn from(value: EncodeError) -> Self {
        Self::new("invalid_input", "encode_error", value.to_string())
    }
}

impl From<serde_json::Error> for ProbeError {
    fn from(value: serde_json::Error) -> Self {
        Self::new(
            "protocol_incompatible",
            "protocol_error",
            format!("malformed helper JSON payload: {value}"),
        )
    }
}

#[derive(Serialize)]
pub struct Probe {
    pub node: Node,
    pub activity: Observation,
    pub titles: Option<Vec<ActivityTitle>>,
    pub focus: Observation,
    pub save_snapshot_v1: Option<bool>,
}

#[derive(Serialize)]
pub struct Node {
    pub helper_version: String,
    pub firmware: String,
    pub instance_id: u64,
}

#[derive(Debug, PartialEq, Serialize)]
#[serde(tag = "state", rename_all = "snake_case")]
pub enum Observation {
    Game { title_id: String },
    NoReportedTitle,
    Unknown,
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize)]
pub struct FsListEntry {
    pub name: String,
    pub kind: &'static str,
    pub size: u64,
    pub mtime: u64,
}

#[derive(Deserialize)]
struct Activity {
    ok: Option<bool>,
    current_title: String,
    titles: Option<Vec<ActivityTitle>>,
}

#[derive(Deserialize, Serialize)]
pub struct ActivityTitle {
    pub title_id: String,
    pub name: Option<String>,
    #[serde(default)]
    pub launches: u32,
    #[serde(default)]
    pub total_seconds: u32,
    #[serde(default)]
    pub last_seen_ts: i64,
    #[serde(default)]
    pub last_launch_ts: i64,
    pub session_active: Option<bool>,
}
#[derive(Deserialize)]
struct Focus {
    ok: bool,
    focus_available: Option<bool>,
    focus_app_id: Option<i64>,
    apps: Vec<FocusApp>,
}

#[derive(Deserialize)]
struct FocusApp {
    app_id: i64,
    title_id: String,
}

#[derive(Debug, Clone, PartialEq, Eq, Default)]
struct FsEntryWire {
    name: String,
    kind: u8,
    size: u64,
    mtime: u64,
}

impl Message for FsEntryWire {
    const NAME: &'static str = "FsEntry";

    fn encode_into(&self, w: &mut Writer) -> std::result::Result<(), EncodeError> {
        w.str(&self.name)?;
        w.u8(self.kind);
        w.u64(self.size);
        if self.mtime > 0 {
            w.u16(1);
            w.ext(1, |f| {
                f.u64(self.mtime);
                Ok(())
            })?;
        } else {
            w.u16(0);
        }
        Ok(())
    }

    fn decode(b: &[u8]) -> std::result::Result<Self, DecodeError> {
        let mut r = Reader::new(b);
        let name = r.str()?;
        let kind = r.u8()?;
        let size = r.u64()?;
        let mut mtime = 0u64;
        let mut seen_mtime = false;
        let ext_n = r.u16()?;
        for _ in 0..ext_n {
            let tag = r.u16()?;
            let len = r.u32()? as usize;
            let v = r.take(len)?;
            if tag == 1 {
                if seen_mtime {
                    return Err(DecodeError::DupExt(tag));
                }
                seen_mtime = true;
                let mut er = Reader::new(v);
                mtime = er.u64()?;
                er.finish()?;
            }
        }
        r.finish()?;
        Ok(Self {
            name,
            kind,
            size,
            mtime,
        })
    }
}

pub fn key_fingerprint(key: &[u8; 32]) -> String {
    let hex = ava1::hex::encode(key);
    format!(
        "{}:{}:{}:{}",
        &hex[0..4],
        &hex[4..8],
        &hex[8..12],
        &hex[12..16]
    )
}

fn title_id(s: &str) -> Option<String> {
    let bytes = s.as_bytes();
    (bytes.len() == 9
        && (bytes.starts_with(b"PPSA") || bytes.starts_with(b"CUSA"))
        && bytes[4..].iter().all(u8::is_ascii_digit))
    .then(|| s.to_owned())
}

fn validate_remote_path(path: &str) -> Result<()> {
    if !path.starts_with('/')
        || path.len() > 1024
        || path.contains('\\')
        || path.bytes().any(|b| b < 32 || b == 127)
        || path.split('/').any(|seg| seg == "..")
    {
        return Err(ProbeError::new(
            "invalid_input",
            "invalid_path",
            "remote path must be an absolute path without '..' segments",
        ));
    }
    Ok(())
}

fn decode_activity(data: &[u8]) -> Result<(Observation, Option<Vec<ActivityTitle>>)> {
    let value: Activity = serde_json::from_slice(data)?;
    if value.ok == Some(false) {
        return Ok((Observation::Unknown, None));
    }
    let observation = match title_id(&value.current_title) {
        Some(title_id) => Observation::Game { title_id },
        None if value.current_title.is_empty() => Observation::NoReportedTitle,
        _ => Observation::Unknown,
    };
    Ok((
        observation,
        value.titles.map(|mut titles| {
            titles.retain(|title| title_id(&title.title_id).is_some());
            titles
        }),
    ))
}

fn decode_focus(data: &[u8]) -> Result<Observation> {
    let value: Focus = serde_json::from_slice(data)?;
    if value.ok && value.focus_available == Some(true) {
        if let Some(id) = value.focus_app_id.filter(|id| *id > 0) {
            if let Some(title_id) = value
                .apps
                .iter()
                .find(|app| app.app_id == id)
                .and_then(|app| title_id(&app.title_id))
            {
                return Ok(Observation::Game { title_id });
            }
        }
    }
    Ok(Observation::Unknown)
}

fn decode_status(body: &[u8]) -> Result<Node> {
    let mut reader = Reader::new(body);
    let node = Node {
        helper_version: reader.str()?,
        firmware: reader.str()?,
        instance_id: reader.u64()?,
    };
    // Remaining fixed fields: start time, command count, reason, flags and fan settings.
    reader.take(24)?;
    for _ in 0..reader.u16()? {
        reader.u16()?;
        let size = reader.u32()?;
        reader.take(size as usize)?;
    }
    reader.finish()?;
    if node.helper_version.trim().is_empty() || node.firmware.trim().is_empty() {
        return Err(ProbeError::new(
            "protocol_incompatible",
            "protocol_error",
            "PS5 helper status is missing version information",
        ));
    }
    Ok(node)
}

fn encode_fs_list(path: &str, offset: u32, limit: u16) -> Result<Vec<u8>> {
    let mut w = Writer::new();
    w.str(path)?;
    w.u32(offset);
    w.u16(limit);
    w.u16(0);
    Ok(w.buf)
}

fn decode_fs_list_result(body: &[u8]) -> Result<(Vec<FsListEntry>, u32, bool)> {
    let mut r = Reader::new(body);
    let raw_entries = r.records::<FsEntryWire>()?;
    let total_scanned = r.u32()?;
    let more = r.u8()? != 0;
    let ext_n = r.u16()?;
    for _ in 0..ext_n {
        r.u16()?;
        let len = r.u32()? as usize;
        r.take(len)?;
    }
    r.finish()?;
    let entries = raw_entries
        .into_iter()
        .map(|e| FsListEntry {
            name: e.name,
            kind: match e.kind {
                0 => "file",
                1 => "dir",
                2 => "link",
                3 => "other",
                _ => "unknown",
            },
            size: e.size,
            mtime: e.mtime,
        })
        .collect();
    Ok((entries, total_scanned, more))
}

fn encode_fs_read(path: &str, offset: u64, len: u32, flags: u32) -> Result<Vec<u8>> {
    let mut w = Writer::new();
    w.str(path)?;
    w.u64(offset);
    w.u32(len);
    w.u32(flags);
    w.u16(0);
    Ok(w.buf)
}

fn decode_fs_read_result(body: &[u8]) -> Result<(Vec<u8>, bool)> {
    let mut r = Reader::new(body);
    let data = r.bytes()?;
    let eof = r.u8()? != 0;
    let ext_n = r.u16()?;
    for _ in 0..ext_n {
        r.u16()?;
        let len = r.u32()? as usize;
        r.take(len)?;
    }
    r.finish()?;
    Ok((data, eof))
}

async fn rpc_with_timeout(
    session: &Session,
    method: u16,
    body: &[u8],
    timeout: Duration,
    fs_context: bool,
) -> Result<Vec<u8>> {
    let response = session.rpc_within(method, body, timeout).await?;
    if response.status != STATUS_OK {
        return Err(match response.status {
            ERR_NOT_PAIRED => ProbeError::new(
                "pairing_required",
                "not_paired",
                "console requires pairing before read-only queries",
            ),
            ERR_UNKNOWN_METHOD => ProbeError::new(
                "protocol_incompatible",
                "unsupported_method",
                format!("PS5 helper does not support read-only method {method}"),
            ),
            ERR_UNSUPPORTED_VERSION | ERR_PROTOCOL => ProbeError::new(
                "protocol_incompatible",
                "protocol_error",
                format!(
                    "read-only method {method} returned protocol error {}",
                    response.status
                ),
            ),
            ERR_PATH if fs_context => ProbeError::new(
                "fs_error",
                "path_error",
                "requested path was refused or not found by the PS5 helper",
            ),
            ERR_IO if fs_context => ProbeError::new(
                "fs_error",
                "io_error",
                "PS5 helper reported an I/O error reading the requested path",
            ),
            ERR_BUSY => ProbeError::new(
                "unreachable",
                "busy",
                "PS5 helper is busy; try again shortly",
            ),
            status => ProbeError::new(
                "unreachable",
                "rpc_error",
                format!("read-only method {method} returned status {status}"),
            ),
        });
    }
    Ok(response.body)
}

async fn rpc(session: &Session, method: u16, body: &[u8]) -> Result<Vec<u8>> {
    rpc_with_timeout(session, method, body, RPC_TIMEOUT, false).await
}

async fn observe<T>(session: &Session, method: u16, parse: fn(&[u8]) -> Result<T>) -> Result<T> {
    let body = MgmtText {
        body: vec![],
        more: None,
    }
    .to_bytes()?;
    let reply = MgmtText::decode(&rpc(session, method, &body).await?)?;
    if reply.more.unwrap_or(0) != 0 {
        return Err(ProbeError::new(
            "protocol_incompatible",
            "protocol_error",
            "unexpected partial observation",
        ));
    }
    parse(&reply.body)
}

pub async fn read(session: &Session) -> Result<Probe> {
    let node = decode_status(&rpc(session, NODE_STATUS, &[]).await?)?;
    let (activity, focus, snapshot) = tokio::join!(
        observe(session, ACTIVITY_GET, decode_activity),
        observe(session, PROC_FOCUS, decode_focus),
        snapshot_call(session, json!({"snapshot_op":"probe"}), RPC_TIMEOUT),
    );
    let (activity, titles) = activity.unwrap_or((Observation::Unknown, None));
    Ok(Probe {
        node,
        activity,
        titles,
        focus: focus.unwrap_or(Observation::Unknown),
        save_snapshot_v1: match snapshot {
            Ok(_) => Some(true),
            Err(err) if matches!(err.reason, "snapshot_unsupported" | "unsupported_method") => {
                Some(false)
            }
            Err(_) => None,
        },
    })
}

fn snapshot_protocol_error() -> ProbeError {
    ProbeError::new(
        "protocol_incompatible",
        "protocol_error",
        "invalid save snapshot response",
    )
}

async fn snapshot_call(session: &Session, request: Value, timeout: Duration) -> Result<Value> {
    // None of these requests contains an image path. Older helpers only report
    // their mount status and never perform an interactive mount or close.
    let body = MgmtText {
        body: request.to_string().into_bytes(),
        more: None,
    }
    .to_bytes()?;
    let reply =
        MgmtText::decode(&rpc_with_timeout(session, SAVE_MOUNT, &body, timeout, false).await?)?;
    if reply.more.unwrap_or(0) != 0 {
        return Err(snapshot_protocol_error());
    }
    let value: Value = serde_json::from_slice(&reply.body)?;
    if value.get("save_snapshot").is_none() && value["mounted"].is_boolean() {
        return Err(ProbeError::new(
            "protocol_incompatible",
            "snapshot_unsupported",
            "PS5 helper does not support save snapshots",
        ));
    }
    if value["save_snapshot"].as_u64() != Some(1) {
        return Err(snapshot_protocol_error());
    }
    match value["snapshot_ok"].as_bool() {
        Some(true) => Ok(value),
        Some(false) => {
            let (reason, detail) = match value["err"].as_str() {
                Some("game_running") => ("game_running", "close GTA VI before refreshing saves"),
                Some("save_busy") => ("save_busy", "another save operation is active"),
                Some("no_saves") => ("no_saves", "no GTA VI story saves were found"),
                Some("activity_unknown") => (
                    "activity_unknown",
                    "the helper could not check game activity",
                ),
                Some("snapshot_expired") => ("snapshot_expired", "the save snapshot expired"),
                Some("save_changed") => ("save_changed", "the source save changed during export"),
                _ => (
                    "snapshot_failed",
                    "the PS5 helper could not export a complete save snapshot",
                ),
            };
            Err(ProbeError::new("save_error", reason, detail))
        }
        None => Err(snapshot_protocol_error()),
    }
}

pub async fn save_snapshot(session: &Session, uid: &str) -> Result<Vec<u8>> {
    if uid.len() != 8
        || !uid
            .bytes()
            .all(|b| b.is_ascii_digit() || (b'a'..=b'f').contains(&b))
    {
        return Err(ProbeError::new(
            "invalid_input",
            "invalid_profile",
            "PS5 profile must be eight lowercase hexadecimal digits",
        ));
    }
    let open = snapshot_call(
        session,
        json!({"snapshot_op":"open", "uid":uid}),
        Duration::from_secs(90),
    )
    .await?;
    let token = open["token"]
        .as_str()
        .filter(|s| s.len() == 32 && s.bytes().all(|b| b.is_ascii_hexdigit()))
        .ok_or_else(snapshot_protocol_error)?;
    let result = async {
        let size = open["size"]
            .as_u64()
            .filter(|n| *n > 4 && *n <= SNAPSHOT_MAX as u64)
            .ok_or_else(snapshot_protocol_error)? as usize;
        let mut out = Vec::with_capacity(size);
        while out.len() < size {
            let offset = out.len();
            let chunk = snapshot_call(
                session,
                json!({"snapshot_op":"read", "token":token,"offset":offset}),
                FS_RPC_TIMEOUT,
            )
            .await?;
            let count = (size - offset).min(SNAPSHOT_CHUNK);
            let hex = chunk["data"].as_str().filter(|s| s.len() == count * 2);
            let bytes = hex
                .and_then(ava1::hex::decode)
                .ok_or_else(snapshot_protocol_error)?;
            if chunk["offset"].as_u64() != Some(offset as u64) || bytes.len() != count {
                return Err(snapshot_protocol_error());
            }
            out.extend(bytes);
        }
        if !out.starts_with(b"PVS1") {
            return Err(snapshot_protocol_error());
        }
        Ok(out)
    }
    .await;
    // Even on a malformed chunk, release the snapshot. If the connection
    // was lost, the helper independently expires its anonymous temp file.
    let close = snapshot_call(
        session,
        json!({"snapshot_op":"close","token":token}),
        RPC_TIMEOUT,
    )
    .await;
    let out = result?;
    close?;
    Ok(out)
}

pub async fn fs_list(session: &Session, path: &str) -> Result<Vec<FsListEntry>> {
    validate_remote_path(path)?;
    let mut all = Vec::new();
    let mut offset: u32 = 0;
    loop {
        let req = encode_fs_list(path, offset, FS_LIST_PAGE_LIMIT)?;
        let raw = rpc_with_timeout(session, FS_LIST, &req, FS_RPC_TIMEOUT, true).await?;
        let (page, _total_scanned, more) = decode_fs_list_result(&raw)?;
        let count = page.len();
        all.extend(page);
        if all.len() > FS_LIST_MAX_ENTRIES
            || (more && (count == 0 || all.len() >= FS_LIST_MAX_ENTRIES))
        {
            return Err(ProbeError::new(
                "fs_error",
                "incomplete_listing",
                "PS5 directory listing did not complete within limits",
            ));
        }
        if !more {
            break;
        }
        offset = offset.saturating_add(count as u32);
    }
    Ok(all)
}

pub fn validate_capture_path(path: &str) -> Result<()> {
    validate_remote_path(path)?;
    let suffix = path.rsplit_once('.').map(|(_, e)| e.to_ascii_lowercase());
    let root_ok = match suffix.as_deref() {
        Some("jxr" | "jpg" | "jpeg" | "png") => path.starts_with("/user/av_contents/photo/"),
        Some("mp4" | "webm" | "mkv" | "mov") => path.starts_with("/user/av_contents/video/"),
        _ => false,
    };
    if !root_ok
        || path[1..]
            .split('/')
            .any(|s| s.is_empty() || s == "." || s.eq_ignore_ascii_case("thumbnails"))
    {
        return Err(ProbeError::new(
            "invalid_input",
            "invalid_capture_path",
            "only individual PS5 screenshots and videos can be deleted",
        ));
    }
    Ok(())
}

pub async fn delete_capture(session: &Session, path: &str, expected_size: u64) -> Result<()> {
    validate_capture_path(path)?;
    let (parent, leaf) = path.rsplit_once('/').expect("validated absolute path");
    let listing = fs_list(session, parent).await?;
    // The official delete operation can delete trees. Only hand it a listed
    // regular file of the expected size, never a folder or symlink.
    if expected_size == 0
        || !listing
            .iter()
            .any(|e| e.name == leaf && e.kind == "file" && e.size == expected_size)
    {
        return Err(ProbeError::new(
            "fs_error",
            "capture_changed",
            "the PS5 original no longer matches the archived capture",
        ));
    }
    let job_id = ava1::keys::random_bytes::<16>().map_err(ProbeError::from_io)?;
    let req = JobRun {
        job_id,
        op: JOB_DELETE,
        args: json!({"path": path}).to_string().into_bytes(),
    }
    .to_bytes()?;
    let progress_req = JobRef { job_id }.to_bytes()?;
    let deadline = tokio::time::Instant::now() + Duration::from_secs(20);
    let mut reply = rpc_with_timeout(session, METHOD_JOB_RUN, &req, RPC_TIMEOUT, true).await?;
    loop {
        let status = Status::decode(&reply)?;
        if status.job_id != job_id {
            return Err(ProbeError::new(
                "protocol_incompatible",
                "wrong_delete_job",
                "PS5 returned a different cleanup job",
            ));
        }
        match status.state {
            Some(1) if status.code.unwrap_or(STATUS_OK) == STATUS_OK => return Ok(()),
            Some(0) => {}
            _ => {
                return Err(ProbeError::new(
                    "fs_error",
                    "capture_delete_failed",
                    "the PS5 refused or could not complete cleanup",
                ))
            }
        }
        if tokio::time::Instant::now() >= deadline {
            return Err(ProbeError::new(
                "unreachable",
                "delete_unconfirmed",
                "cleanup result not confirmed; sync before trying again",
            ));
        }
        tokio::time::sleep(Duration::from_millis(150)).await;
        reply =
            rpc_with_timeout(session, METHOD_JOB_STATUS, &progress_req, RPC_TIMEOUT, true).await?;
    }
}

pub async fn fs_read(
    session: &Session,
    path: &str,
    max_bytes: usize,
    unsafe_read: bool,
) -> Result<Vec<u8>> {
    let mut out = Vec::new();
    fs_read_into(session, path, max_bytes, unsafe_read, &mut out).await?;
    Ok(out)
}

pub async fn fs_read_into(
    session: &Session,
    path: &str,
    max_bytes: usize,
    unsafe_read: bool,
    out: &mut impl io::Write,
) -> Result<()> {
    validate_remote_path(path)?;
    let mut offset: u64 = 0;
    let flags = if unsafe_read { FSR_UNSAFE } else { 0 };
    loop {
        let remaining = max_bytes - offset as usize;
        let ask = if remaining == 0 {
            1u32
        } else {
            remaining.min(FS_READ_MAX as usize) as u32
        };
        let req = encode_fs_read(path, offset, ask, flags)?;
        let raw = rpc_with_timeout(session, FS_READ, &req, FS_RPC_TIMEOUT, true).await?;
        let (chunk, eof) = decode_fs_read_result(&raw)?;
        if chunk.len() > remaining {
            return Err(ProbeError::new(
                "fs_error",
                "file_too_large",
                format!("remote file exceeds read limit of {max_bytes} bytes"),
            ));
        }
        let n = chunk.len();
        out.write_all(&chunk).map_err(ProbeError::from_io)?;
        offset = offset.saturating_add(n as u64);
        if eof {
            break;
        }
        if n == 0 {
            return Err(ProbeError::new(
                "fs_error",
                "incomplete_read",
                "PS5 file read stopped before reaching the end",
            ));
        }
    }
    Ok(())
}

#[cfg(test)]
mod tests;

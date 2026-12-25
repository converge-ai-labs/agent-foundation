use std::{
    collections::{BTreeMap, BTreeSet, VecDeque},
    io::{Read, Seek, SeekFrom},
    sync::{
        Arc, Mutex as StdMutex, PoisonError,
        atomic::{AtomicBool, AtomicUsize, Ordering},
    },
    time::{Duration, Instant},
};

use sha2::{Digest, Sha256};
use tokio::{
    io::{AsyncReadExt, AsyncSeekExt, AsyncWriteExt},
    sync::{Mutex, Notify, OwnedSemaphorePermit, Semaphore, SemaphorePermit, mpsc, watch},
};

use crate::{
    capacity::{ResourceCapacity, ResourcePermit},
    computer::screen::ScreenCapture,
    eip::{
        ContentDigest, DataFrame, DataFrameKind, DataResetStatus, EIPPath, FileInfo, FileKind,
        FileReadCompletion, FileReaderCloseResult, FileReaderHandle, FileReaderOpenParams,
        FileReaderOpenResult, FileWriteMode, FileWriterAbortStatus, FileWriterCommitParams,
        FileWriterHandle, FileWriterOpenParams, FileWriterOpenResult,
    },
    filesystem::{DeviceFilesystem, PathError, StagedCandidate, StagingReservation},
    operation::{LedgerError, OperationInterruption, OperationLedger, ShortIdAllocator},
};

#[derive(Clone)]
pub(crate) struct TransferRegistry {
    inner: Arc<TransferInner>,
}

struct TransferInner {
    session_id: String,
    state: StdMutex<TransferState>,
    outbound: StdMutex<Option<mpsc::Sender<DataFrame>>>,
    max_frame_bytes: usize,
    max_transfer_bytes: u64,
    max_records: usize,
    max_active: usize,
    capacity: ResourceCapacity,
    terminal_ttl: Duration,
    idle_ttl: Duration,
    max_duration: Duration,
    #[cfg(test)]
    max_operation_duration: Duration,
    #[cfg(all(test, feature = "desktop", target_os = "linux"))]
    before_image_publish: StdMutex<Option<Box<dyn FnOnce() + Send>>>,
    selector_ids: ShortIdAllocator,
    screen_stream_slot: Arc<Semaphore>,
    attachments: Arc<AtomicUsize>,
    active_producers: AtomicUsize,
    producers_idle: Notify,
}

#[derive(Default)]
struct TransferState {
    records: BTreeMap<String, TransferRecord>,
    detached_handles: BTreeSet<String>,
    terminal_access: BTreeMap<String, Instant>,
    reservations: usize,
    route_generation: u64,
    session_closed: bool,
}

// Count data routes independently of the record locks held across disk I/O.
struct Attachment(Arc<AtomicUsize>);

impl Drop for Attachment {
    fn drop(&mut self) {
        self.0.fetch_sub(1, Ordering::Relaxed);
    }
}

struct ProducerGuard {
    inner: Arc<TransferInner>,
    producing: Arc<AtomicBool>,
}

impl Drop for ProducerGuard {
    fn drop(&mut self) {
        self.producing.store(false, Ordering::Release);
        self.inner.active_producers.fetch_sub(1, Ordering::AcqRel);
        self.inner.producers_idle.notify_waiters();
    }
}

pub(crate) struct TransferReservation {
    registry: TransferRegistry,
    route_generation: u64,
    capacity: Option<ResourcePermit>,
    active: bool,
}

#[derive(Clone)]
enum TransferRecord {
    Reader(Arc<Mutex<ReaderRecord>>),
    Writer(Arc<Mutex<WriterRecord>>),
}

enum ReaderSource {
    File(std::fs::File),
    Bytes(std::io::Cursor<Vec<u8>>, StagingReservation),
    Screen(ScreenSource),
}

// Isolated workers also reserve from the parent Device's shared transfer capacity.
static SCREEN_STREAM_SLOTS: Semaphore = Semaphore::const_new(8);

struct ScreenSource {
    capture: ScreenCapture,
    _instance_slot: SemaphorePermit<'static>,
    _session_slot: OwnedSemaphorePermit,
}

struct ReaderRecord {
    capacity: Option<ResourcePermit>,
    producing: Arc<AtomicBool>,
    handle: String,
    file: Option<ReaderSource>,
    start_offset: u64,
    max_bytes: u64,
    is_screen_stream: bool,
    was_attached: bool,
    attachment: Option<Attachment>,
    phase: ReaderPhase,
    produced: u64,
    outstanding: VecDeque<u64>,
    credit_changed: Arc<Notify>,
    digest: Option<ContentDigest>,
    deadline: Instant,
    last_progress: Instant,
    cancellation: watch::Sender<bool>,
    close_result: Option<FileReaderCloseResult>,
}

impl ReaderRecord {
    fn finish(&mut self, phase: ReaderPhase) {
        self.phase = phase;
        self.attachment = None;
    }

    fn expired(&self, idle_ttl: Duration) -> bool {
        if self.is_screen_stream
            && self.phase == ReaderPhase::Streaming
            && self.outstanding.is_empty()
        {
            // Diff suppression pauses the byte stream with no outstanding credit.
            self.deadline <= Instant::now()
        } else {
            expired(self.deadline, self.last_progress, idle_ttl)
        }
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum ReaderPhase {
    Open,
    Streaming,
    AwaitingAck,
    // Expiry stops native work but has not claimed a terminal RESET publication.
    Expired,
    Reset,
    Closed,
}

struct WriterRecord {
    capacity: Option<ResourcePermit>,
    handle: String,
    path: EIPPath,
    mode: FileWriteMode,
    executable: Option<bool>,
    candidate: Option<StagedCandidate>,
    file: Option<tokio::fs::File>,
    attachment: Option<Attachment>,
    phase: WriterPhase,
    transferred: u64,
    prefix_bytes: u64,
    prefix_digest: Option<ContentDigest>,
    hasher: Sha256,
    digest: Option<ContentDigest>,
    max_transfer_bytes: u64,
    deadline: Instant,
    last_progress: Instant,
}

impl WriterRecord {
    fn abort(&mut self) {
        self.phase = WriterPhase::Aborted;
        self.attachment = None;
    }
}

#[derive(Clone, Copy, PartialEq, Eq)]
enum WriterPhase {
    Open,
    Receiving,
    Sealed,
    Committing,
    Committed,
    UnknownOutcome,
    Aborted,
}

pub(crate) struct WriterCommit {
    registry: TransferRegistry,
    record: Arc<Mutex<WriterRecord>>,
    handle: String,
    path: EIPPath,
    mode: FileWriteMode,
    executable: Option<bool>,
    candidate: StagedCandidate,
    transferred: u64,
    prefix_bytes: u64,
    prefix_digest: Option<ContentDigest>,
    transfer_digest: ContentDigest,
}

pub(crate) struct WriterCommitOutput {
    pub(crate) info: FileInfo,
    pub(crate) transferred_bytes: u64,
    pub(crate) transfer_digest: ContentDigest,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub(crate) enum TransferError {
    InvalidHandle,
    WrongKind,
    WrongState,
    Conflict,
    IntegrityMismatch,
    Expired,
    Busy,
    Quota,
    Unsupported,
    Denied,
    NotFound,
    Limit,
    Source,
    Protocol,
    Cancelled,
    Timeout,
    UnknownOutcome,
    CleanupFailed,
    SessionClosed,
    Internal,
}

/// Buffering for one public transfer route, also used as the worker relay floor.
pub(crate) const TRANSFER_ROUTE_FRAMES: usize = 16;

impl DataFrame {
    pub(crate) fn cancel_transfer(session_id: String, handle: String) -> Self {
        Self {
            session_id,
            handle,
            kind: DataFrameKind::Reset,
            offset: 0,
            payload: Vec::new(),
            reset_status: Some(DataResetStatus::Cancelled),
        }
    }
}

pub(crate) fn reset_status(error: TransferError) -> DataResetStatus {
    match error {
        TransferError::Denied
        | TransferError::NotFound
        | TransferError::InvalidHandle
        | TransferError::WrongKind => DataResetStatus::Denied,
        TransferError::Expired | TransferError::Timeout => DataResetStatus::Expired,
        TransferError::Source => DataResetStatus::Source,
        TransferError::Busy | TransferError::Quota | TransferError::Limit => DataResetStatus::Limit,
        TransferError::Protocol | TransferError::WrongState | TransferError::Conflict => {
            DataResetStatus::Protocol
        }
        TransferError::Cancelled | TransferError::SessionClosed => DataResetStatus::Cancelled,
        TransferError::IntegrityMismatch
        | TransferError::Unsupported
        | TransferError::UnknownOutcome
        | TransferError::CleanupFailed
        | TransferError::Internal => DataResetStatus::Internal,
    }
}

impl TransferRegistry {
    fn track_attachment(&self) -> Attachment {
        self.inner.attachments.fetch_add(1, Ordering::Relaxed);
        Attachment(self.inner.attachments.clone())
    }

    pub(crate) fn work_active(&self) -> bool {
        self.inner.attachments.load(Ordering::Relaxed) != 0
    }

    /// Unlike attached routes, monitoring also counts pending handles.
    pub(crate) fn active_count(&self) -> Option<u64> {
        let state = self.inner.state.try_lock().ok()?;
        Some((state.records.len() - state.terminal_access.len()) as u64)
    }

    #[cfg(test)]
    pub(crate) async fn hold_writer(&self, handle: &str) -> impl Drop {
        let TransferRecord::Writer(record) = self.record(handle).unwrap() else {
            panic!("expected writer");
        };
        record.lock_owned().await
    }

    pub(crate) fn new(
        config: &crate::config::Config,
        session_id: String,
        selector_ids: ShortIdAllocator,
        capacity: ResourceCapacity,
    ) -> Result<Self, TransferError> {
        Ok(Self {
            inner: Arc::new(TransferInner {
                session_id,
                capacity,
                state: StdMutex::new(TransferState::default()),
                outbound: StdMutex::new(None),
                max_frame_bytes: usize::try_from(config.limits.max_transfer_frame_bytes)
                    .map_err(|_| TransferError::Internal)?,
                max_transfer_bytes: config.limits.max_staged_file_bytes,
                max_records: usize::try_from(config.limits.max_file_transfer_records)
                    .map_err(|_| TransferError::Internal)?,
                max_active: usize::try_from(config.limits.max_concurrent_file_transfers)
                    .map_err(|_| TransferError::Internal)?,
                terminal_ttl: Duration::from_millis(config.limits.file_transfer_record_ttl_ms),
                idle_ttl: Duration::from_millis(config.limits.file_transfer_idle_ttl_ms),
                max_duration: Duration::from_millis(config.limits.max_file_transfer_duration_ms),
                #[cfg(test)]
                max_operation_duration: Duration::from_millis(
                    config.limits.max_operation_duration_ms,
                ),
                #[cfg(all(test, feature = "desktop", target_os = "linux"))]
                before_image_publish: StdMutex::new(None),
                selector_ids,
                screen_stream_slot: Arc::new(Semaphore::new(1)),
                attachments: Arc::default(),
                active_producers: AtomicUsize::new(0),
                producers_idle: Notify::new(),
            }),
        })
    }

    pub(crate) fn begin_session_close(&self) {
        self.inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .session_closed = true;
    }

    pub(crate) fn attach(&self, sender: mpsc::Sender<DataFrame>) -> Result<(), TransferError> {
        let mut state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        let mut outbound = self
            .inner
            .outbound
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        if outbound.is_some() {
            return Err(TransferError::Conflict);
        }
        state.session_closed = false;
        *outbound = Some(sender);
        Ok(())
    }

    #[cfg(test)]
    fn open_reader(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileReaderOpenParams,
    ) -> std::future::Ready<Result<FileReaderOpenResult, TransferError>> {
        std::future::ready(
            self.route_generation()
                .and_then(|generation| self.open_reader_for(filesystem, params, generation)),
        )
    }

    pub(crate) fn open_reader_for(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileReaderOpenParams,
        route_generation: u64,
    ) -> Result<FileReaderOpenResult, TransferError> {
        let reservation = self.reserve_record_for(Some(route_generation))?;
        let filesystem = Arc::clone(filesystem);
        let opened = filesystem
            .open_regular(&params.path)
            .map_err(map_path_error)?;
        let info = file_info(&params.path, &opened.metadata);
        let start_offset = params.byte_range.as_ref().map_or(0, |range| range.offset);
        let available = opened.metadata.len().saturating_sub(start_offset);
        let max_bytes = params
            .byte_range
            .as_ref()
            .and_then(|range| range.length)
            .map_or(available, |length| length.min(available));
        if max_bytes > self.inner.max_transfer_bytes {
            return Err(TransferError::Limit);
        }
        let (deadline, duration) = self.transfer_deadline(params.transfer_timeout_ms)?;
        let expires_at = display_expiry(duration)?;
        let handle = self
            .inner
            .selector_ids
            .next("reader")
            .map_err(map_ledger_error)?;
        let (cancellation, _) = watch::channel(false);
        let record = Arc::new(Mutex::new(ReaderRecord {
            capacity: None,
            producing: Arc::new(AtomicBool::new(false)),
            handle: handle.clone(),
            file: Some(ReaderSource::File(opened.file)),
            is_screen_stream: false,
            start_offset,
            max_bytes,
            was_attached: false,
            attachment: None,
            phase: ReaderPhase::Open,
            produced: 0,
            outstanding: VecDeque::new(),
            credit_changed: Arc::new(Notify::new()),
            digest: None,
            deadline,
            last_progress: Instant::now(),
            cancellation,
            close_result: None,
        }));
        reservation.insert(handle.clone(), TransferRecord::Reader(record))?;
        Ok(FileReaderOpenResult {
            reader: FileReaderHandle(handle),
            info,
            expires_at,
        })
    }

    /// Publish bounded, immutable screenshot bytes through the existing data plane.
    #[cfg(test)]
    async fn open_image_reader(
        &self,
        bytes: Vec<u8>,
        staging: StagingReservation,
    ) -> Result<(FileReaderHandle, chrono::DateTime<chrono::Utc>), TransferError> {
        self.expire().await;
        let reservation = self.reserve_record()?;
        self.publish_image_reader(reservation, bytes, staging, &|| None, || ())
            .map(|(reader, expires, ())| (reader, expires))
    }

    #[cfg(all(test, feature = "desktop", target_os = "linux"))]
    pub(crate) fn before_next_image_publication(&self, hook: impl FnOnce() + Send + 'static) {
        *self.inner.before_image_publish.lock().unwrap() = Some(Box::new(hook));
    }

    pub(crate) fn publish_image_reader<T>(
        &self,
        reservation: TransferReservation,
        bytes: Vec<u8>,
        mut staging: StagingReservation,
        interrupted: &dyn Fn() -> Option<OperationInterruption>,
        publish: impl FnOnce() -> T,
    ) -> Result<(FileReaderHandle, chrono::DateTime<chrono::Utc>, T), TransferError> {
        if bytes.is_empty() || bytes.len() as u64 > self.inner.max_transfer_bytes {
            return Err(TransferError::Limit);
        }
        staging
            .shrink_to(bytes.len() as u64)
            .map_err(map_path_error)?;
        let (deadline, duration) = self.transfer_deadline(None)?;
        let expires_at = display_expiry(duration)?;
        let handle = self
            .inner
            .selector_ids
            .next("screen")
            .map_err(map_ledger_error)?;
        let (cancellation, _) = watch::channel(false);
        let record = Arc::new(Mutex::new(ReaderRecord {
            capacity: None,
            producing: Arc::new(AtomicBool::new(false)),
            handle: handle.clone(),
            max_bytes: bytes.len() as u64,
            file: Some(ReaderSource::Bytes(std::io::Cursor::new(bytes), staging)),
            is_screen_stream: false,
            start_offset: 0,
            was_attached: false,
            attachment: None,
            phase: ReaderPhase::Open,
            produced: 0,
            outstanding: VecDeque::new(),
            credit_changed: Arc::new(Notify::new()),
            digest: None,
            deadline,
            last_progress: Instant::now(),
            cancellation,
            close_result: None,
        }));
        #[cfg(all(test, feature = "desktop", target_os = "linux"))]
        if let Some(hook) = self.inner.before_image_publish.lock().unwrap().take() {
            hook();
        }
        let published = reservation.insert_with(
            handle.clone(),
            TransferRecord::Reader(record),
            interrupted,
            publish,
        )?;
        Ok((FileReaderHandle(handle), expires_at, published))
    }

    pub(crate) fn route_generation(&self) -> Result<u64, TransferError> {
        let state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        if state.session_closed {
            return Err(TransferError::SessionClosed);
        }
        Ok(state.route_generation)
    }

    pub(crate) async fn open_screen_stream(
        &self,
        route_generation: u64,
        capture: ScreenCapture,
        interruption: impl Fn() -> Option<OperationInterruption>,
    ) -> Result<FileReaderHandle, TransferError> {
        check_screen_interruption(interruption())?;
        let reservation = self.reserve_record_for(Some(route_generation))?;
        let session_slot = self
            .inner
            .screen_stream_slot
            .clone()
            .try_acquire_owned()
            .map_err(|_| TransferError::Busy)?;
        let instance_slot = SCREEN_STREAM_SLOTS
            .try_acquire()
            .map_err(|_| TransferError::Busy)?;
        let (deadline, _) = self.transfer_deadline(None)?;
        let handle = self
            .inner
            .selector_ids
            .next("screen-stream")
            .map_err(map_ledger_error)?;
        let (cancellation, _) = watch::channel(false);
        let reader = ReaderRecord {
            capacity: None,
            producing: Arc::new(AtomicBool::new(false)),
            handle: handle.clone(),
            file: Some(ReaderSource::Screen(ScreenSource {
                capture,
                _instance_slot: instance_slot,
                _session_slot: session_slot,
            })),
            start_offset: 0,
            max_bytes: self.inner.max_transfer_bytes,
            is_screen_stream: true,
            was_attached: false,
            attachment: None,
            phase: ReaderPhase::Open,
            produced: 0,
            outstanding: VecDeque::new(),
            credit_changed: Arc::new(Notify::new()),
            digest: None,
            deadline,
            last_progress: Instant::now(),
            cancellation,
            close_result: None,
        };
        check_screen_interruption(interruption())?;
        reservation.insert(
            handle.clone(),
            TransferRecord::Reader(Arc::new(Mutex::new(reader))),
        )?;
        Ok(FileReaderHandle(handle))
    }

    pub(crate) async fn close_screen_stream(
        &self,
        handle: &FileReaderHandle,
    ) -> Result<(), TransferError> {
        let TransferRecord::Reader(reader) = self.record(&handle.0)? else {
            return Err(TransferError::WrongKind);
        };
        let mut state = reader.lock().await;
        if !state.is_screen_stream {
            return Err(TransferError::WrongKind);
        }
        if !state.was_attached {
            // No consumer can accept a RESET, even if this open reader expired.
            state.finish(ReaderPhase::Closed);
            state.cancellation.send_replace(true);
            let producing = state.producing.clone();
            drop(state);
            self.wait_for_reader(&producing).await;
            self.finalize_reader(&reader).await;
            return Ok(());
        }
        drop(state);
        self.handle_reader_frame(
            reader,
            DataFrame::cancel_transfer(self.inner.session_id.clone(), handle.0.clone()),
        )
        .await
    }

    pub(crate) async fn close_reader(
        &self,
        handle: &FileReaderHandle,
    ) -> Result<FileReaderCloseResult, TransferError> {
        let record = match self.record(&handle.0)? {
            TransferRecord::Reader(record) => record,
            TransferRecord::Writer(_) => return Err(TransferError::WrongKind),
        };
        let mut reader = record.lock().await;
        if reader.is_screen_stream {
            return Err(TransferError::WrongKind);
        }
        if let Some(result) = &reader.close_result {
            return Ok(result.clone());
        }
        if reader.expired(self.inner.idle_ttl) {
            reader.cancellation.send_replace(true);
            if !matches!(reader.phase, ReaderPhase::Reset | ReaderPhase::Closed) {
                reader.finish(ReaderPhase::Expired);
            }
            let handle = reader.handle.clone();
            drop(reader);
            self.mark_terminal(&handle);
            return Err(TransferError::Expired);
        }
        if reader.phase != ReaderPhase::AwaitingAck {
            return Err(TransferError::WrongState);
        }
        let completion = FileReadCompletion {
            produced_bytes: reader.produced,
            digest: reader.digest.clone().ok_or(TransferError::Internal)?,
        };
        let result = FileReaderCloseResult { completion };
        reader.finish(ReaderPhase::Closed);
        reader.close_result = Some(result.clone());
        drop(reader);
        self.mark_terminal(&handle.0);
        Ok(result)
    }

    #[cfg(test)]
    async fn open_writer(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileWriterOpenParams,
    ) -> Result<FileWriterOpenResult, TransferError> {
        let deadline = Instant::now() + self.operation_timeout(params.context.timeout_ms)?;
        self.open_writer_for(filesystem, params, self.route_generation()?, deadline)
            .await
    }

    pub(crate) async fn open_writer_for(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileWriterOpenParams,
        route_generation: u64,
        operation_deadline: Instant,
    ) -> Result<FileWriterOpenResult, TransferError> {
        let reservation = self.reserve_record_for(Some(route_generation))?;
        let filesystem = Arc::clone(filesystem);
        let destination = observe_destination(&filesystem, &params.path)?;
        validate_open_mode(params.mode, destination.as_ref())?;
        let mut candidate = filesystem
            .create_candidate(&params.path)
            .map_err(map_path_error)?;
        if params.executable.is_none()
            && let Some(metadata) = &destination
        {
            set_permissions_from(&candidate.file, metadata).map_err(|_| TransferError::Source)?;
        }
        let mut prefix_bytes = 0_u64;
        let mut prefix_digest = None;
        if params.mode == FileWriteMode::Append {
            let opened = filesystem
                .open_regular(&params.path)
                .map_err(map_path_error)?;
            prefix_bytes = opened.metadata.len();
            candidate
                .reserve_bytes(prefix_bytes)
                .map_err(map_path_error)?;
            let mut source = tokio::fs::File::from_std(opened.file).take(prefix_bytes);
            let destination = candidate
                .file
                .try_clone()
                .map(tokio::fs::File::from_std)
                .map_err(|_| TransferError::Internal)?;
            let mut destination = destination;
            let copy = async {
                let mut copied = 0_u64;
                let mut hasher = Sha256::new();
                let mut buffer = [0_u8; 64 * 1024];
                loop {
                    let read = source
                        .read(&mut buffer)
                        .await
                        .map_err(|_| TransferError::Source)?;
                    if read == 0 {
                        break;
                    }
                    destination
                        .write_all(&buffer[..read])
                        .await
                        .map_err(|_| TransferError::Source)?;
                    hasher.update(&buffer[..read]);
                    copied = copied
                        .checked_add(read as u64)
                        .ok_or(TransferError::Limit)?;
                }
                destination
                    .flush()
                    .await
                    .map_err(|_| TransferError::Source)?;
                Ok::<(u64, ContentDigest), TransferError>((
                    copied,
                    ContentDigest {
                        algorithm: "sha256".to_owned(),
                        value: format!("{:x}", hasher.finalize()),
                    },
                ))
            };
            let (copied, digest) = tokio::time::timeout_at(operation_deadline.into(), copy)
                .await
                .map_err(|_| TransferError::Timeout)??;
            if copied != prefix_bytes {
                return Err(TransferError::Conflict);
            }
            prefix_digest = Some(digest);
        }
        let max_transfer_bytes = filesystem.max_file_bytes.saturating_sub(prefix_bytes);
        let writer_file = candidate
            .file
            .try_clone()
            .map(tokio::fs::File::from_std)
            .map_err(|_| TransferError::Internal)?;
        let (deadline, duration) = self.transfer_deadline(params.transfer_timeout_ms)?;
        let expires_at = display_expiry(duration)?;
        let handle = self
            .inner
            .selector_ids
            .next("writer")
            .map_err(map_ledger_error)?;
        let record = Arc::new(Mutex::new(WriterRecord {
            capacity: None,
            handle: handle.clone(),
            path: params.path.clone(),
            mode: params.mode,
            executable: params.executable,
            candidate: Some(candidate),
            file: Some(writer_file),
            attachment: None,
            phase: WriterPhase::Open,
            transferred: 0,
            prefix_bytes,
            prefix_digest,
            hasher: Sha256::new(),
            digest: None,
            max_transfer_bytes,
            deadline,
            last_progress: Instant::now(),
        }));
        if Instant::now() >= operation_deadline {
            return Err(TransferError::Timeout);
        }
        reservation.insert(handle.clone(), TransferRecord::Writer(record))?;
        Ok(FileWriterOpenResult {
            writer: FileWriterHandle(handle),
            max_transfer_bytes,
            expires_at,
        })
    }

    pub(crate) async fn abort_writer(
        &self,
        handle: &FileWriterHandle,
    ) -> Result<FileWriterAbortStatus, TransferError> {
        let record = match self.record(&handle.0)? {
            TransferRecord::Writer(record) => record,
            TransferRecord::Reader(_) => return Err(TransferError::WrongKind),
        };
        let mut writer = record.lock().await;
        let (status, cleanup) = match writer.phase {
            WriterPhase::Committed => (FileWriterAbortStatus::AlreadyCommitted, Ok(())),
            WriterPhase::Committing | WriterPhase::UnknownOutcome => {
                (FileWriterAbortStatus::CommitInProgress, Ok(()))
            }
            WriterPhase::Aborted => (FileWriterAbortStatus::AlreadyAborted, Ok(())),
            _ => {
                writer.abort();
                (
                    FileWriterAbortStatus::Aborted,
                    self.discard_writer_candidate(&mut writer),
                )
            }
        };
        let terminal = matches!(
            status,
            FileWriterAbortStatus::Aborted
                | FileWriterAbortStatus::AlreadyAborted
                | FileWriterAbortStatus::AlreadyCommitted
        );
        drop(writer);
        if terminal {
            self.mark_terminal(&handle.0);
        }
        cleanup?;
        Ok(status)
    }

    pub(crate) async fn prepare_commit(
        &self,
        params: &FileWriterCommitParams,
    ) -> Result<WriterCommit, TransferError> {
        let record = match self.record(&params.writer.0)? {
            TransferRecord::Writer(record) => record,
            TransferRecord::Reader(_) => return Err(TransferError::WrongKind),
        };
        let mut writer = record.lock().await;
        if expired(writer.deadline, writer.last_progress, self.inner.idle_ttl) {
            writer.abort();
            let cleanup = self.discard_writer_candidate(&mut writer);
            drop(writer);
            self.mark_terminal(&params.writer.0);
            cleanup?;
            return Err(TransferError::Expired);
        }
        if writer.phase != WriterPhase::Sealed {
            return Err(TransferError::WrongState);
        }
        let digest = writer.digest.clone().ok_or(TransferError::WrongState)?;
        if params.transferred_bytes != writer.transferred || params.transfer_digest != digest {
            writer.abort();
            let cleanup = self.discard_writer_candidate(&mut writer);
            drop(writer);
            self.mark_terminal(&params.writer.0);
            cleanup?;
            return Err(TransferError::IntegrityMismatch);
        }
        let state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        if state.session_closed {
            return Err(TransferError::SessionClosed);
        }
        let candidate = writer.candidate.take().ok_or(TransferError::Internal)?;
        writer.file.take();
        writer.phase = WriterPhase::Committing;
        drop(state);
        Ok(WriterCommit {
            registry: self.clone(),
            record: Arc::clone(&record),
            handle: writer.handle.clone(),
            path: writer.path.clone(),
            mode: writer.mode,
            executable: writer.executable,
            candidate,
            transferred: writer.transferred,
            prefix_bytes: writer.prefix_bytes,
            prefix_digest: writer.prefix_digest.clone(),
            transfer_digest: digest,
        })
    }

    /// A handle whose open response never fit the envelope has no consumer.
    /// Drop its source or staging candidate and its permits without sending RESET.
    pub(crate) fn discard_unpublished(&self, handle: &str) {
        let record = {
            let mut state = self
                .inner
                .state
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            state.detached_handles.remove(handle);
            state.terminal_access.remove(handle);
            state.records.remove(handle)
        };
        drop(record);
    }

    pub(crate) async fn handle_frame(&self, frame: DataFrame) -> Result<(), TransferError> {
        if frame.session_id != self.inner.session_id {
            return Err(TransferError::Protocol);
        }
        let record = self.record(&frame.handle)?;
        let result = match record.clone() {
            TransferRecord::Reader(reader) => self.handle_reader_frame(reader, frame).await,
            TransferRecord::Writer(writer) => self.handle_writer_frame(writer, frame).await,
        };
        if result.is_err() {
            self.reset_record(&record).await;
        }
        result
    }

    pub(crate) async fn reconcile_committing(&self) {
        let records = {
            let state = self
                .inner
                .state
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            state.records.values().cloned().collect::<Vec<_>>()
        };
        let mut reconciled = Vec::new();
        for record in records {
            if let TransferRecord::Writer(writer) = record {
                let mut writer = writer.lock().await;
                if writer.phase == WriterPhase::Committing {
                    writer.phase = WriterPhase::UnknownOutcome;
                    reconciled.push(writer.handle.clone());
                }
            }
        }
        for handle in reconciled {
            self.mark_terminal(&handle);
        }
    }

    pub(crate) async fn detach(&self) {
        self.close_session().await;
    }

    pub(crate) async fn close_session(&self) -> bool {
        let records = {
            let mut state = self
                .inner
                .state
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            state.session_closed = true;
            // Old native opens can finish after a new route attaches. They may
            // release their reservations, but cannot publish into that route.
            state.route_generation = state
                .route_generation
                .checked_add(1)
                .expect("transfer route generation overflow");
            state.records.values().cloned().collect::<Vec<_>>()
        };
        let mut operation_owned = BTreeSet::new();
        let mut cleanup_failed = BTreeSet::new();
        for record in records {
            match record {
                TransferRecord::Reader(reader) => {
                    let mut reader = reader.lock().await;
                    if reader.phase != ReaderPhase::Closed {
                        reader.cancellation.send_replace(true);
                        reader.finish(ReaderPhase::Closed);
                    }
                }
                TransferRecord::Writer(writer) => {
                    let mut writer = writer.lock().await;
                    if writer.phase == WriterPhase::Committing {
                        operation_owned.insert(writer.handle.clone());
                    } else if !matches!(
                        writer.phase,
                        WriterPhase::Committed | WriterPhase::UnknownOutcome
                    ) {
                        writer.abort();
                        if self.discard_writer_candidate(&mut writer).is_err() {
                            cleanup_failed.insert(writer.handle.clone());
                        }
                    }
                }
            }
        }
        {
            let mut state = self
                .inner
                .state
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            state.records.retain(|handle, _| {
                operation_owned.contains(handle) || cleanup_failed.contains(handle)
            });
            state.detached_handles.extend(operation_owned);
            state
                .detached_handles
                .extend(cleanup_failed.iter().cloned());
            let retained = state.records.keys().cloned().collect::<BTreeSet<_>>();
            state
                .terminal_access
                .retain(|handle, _| retained.contains(handle) && !cleanup_failed.contains(handle));
        }
        self.inner
            .outbound
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .take();
        self.wait_for_producers().await;
        cleanup_failed.is_empty()
    }

    async fn handle_reader_frame(
        &self,
        record: Arc<Mutex<ReaderRecord>>,
        frame: DataFrame,
    ) -> Result<(), TransferError> {
        match frame.kind {
            DataFrameKind::Attach => {
                let mut reader = record.lock().await;
                if reader.phase == ReaderPhase::Expired {
                    return Err(TransferError::Expired);
                }
                if reader.phase != ReaderPhase::Open || frame.offset != 0 {
                    return Err(TransferError::Protocol);
                }
                if reader.expired(self.inner.idle_ttl) {
                    reader.finish(ReaderPhase::Reset);
                    return Err(TransferError::Expired);
                }
                let file = reader.file.take().ok_or(TransferError::Internal)?;
                reader.was_attached = true;
                reader.attachment = Some(self.track_attachment());
                reader.phase = ReaderPhase::Streaming;
                reader.last_progress = Instant::now();
                let handle = reader.handle.clone();
                let mut cancellation = reader.cancellation.subscribe();
                let producer = self.track_producer(reader.producing.clone());
                drop(reader);
                self.send(DataFrame {
                    session_id: self.inner.session_id.clone(),
                    kind: DataFrameKind::Attached,
                    handle: handle.clone(),
                    offset: 0,
                    payload: Vec::new(),
                    reset_status: None,
                })
                .await?;
                let registry = self.clone();
                tokio::spawn(async move {
                    let result = registry
                        .produce_reader(record.clone(), file, handle.clone(), &mut cancellation)
                        .await;
                    // Native I/O ownership ends before any terminal RESET is published.
                    drop(producer);
                    if let Err(status) = result {
                        registry.reset_reader(&record, &handle, status).await;
                    }
                });
                Ok(())
            }
            DataFrameKind::Credit => {
                let mut reader = record.lock().await;
                // Credit already in flight when RESET/close wins cannot revive
                // the transfer and must not produce a second terminal frame.
                if matches!(
                    reader.phase,
                    ReaderPhase::Expired | ReaderPhase::Reset | ReaderPhase::Closed
                ) {
                    return Ok(());
                }
                if reader.phase != ReaderPhase::Streaming
                    || !reader.outstanding.contains(&frame.offset)
                {
                    return Err(TransferError::Protocol);
                }
                while reader.outstanding.pop_front() != Some(frame.offset) {}
                reader.last_progress = Instant::now();
                reader.credit_changed.notify_one();
                Ok(())
            }
            DataFrameKind::EndAck => Err(TransferError::Protocol),
            DataFrameKind::Reset => {
                let mut reader = record.lock().await;
                let acknowledge = !matches!(reader.phase, ReaderPhase::Reset | ReaderPhase::Closed);
                reader.cancellation.send_replace(true);
                if acknowledge {
                    reader.finish(ReaderPhase::Reset);
                }
                let handle = reader.handle.clone();
                let offset = reader.produced;
                let producing = reader.producing.clone();
                drop(reader);
                self.wait_for_reader(&producing).await;
                self.finalize_reader(&record).await;
                if !acknowledge || self.session_closed() {
                    return Ok(());
                }
                self.send(DataFrame {
                    session_id: self.inner.session_id.clone(),
                    kind: DataFrameKind::Reset,
                    handle,
                    offset,
                    payload: Vec::new(),
                    reset_status: frame.reset_status.or(Some(DataResetStatus::Cancelled)),
                })
                .await
            }
            _ => Err(TransferError::Protocol),
        }
    }

    async fn produce_reader(
        &self,
        record: Arc<Mutex<ReaderRecord>>,
        file: ReaderSource,
        handle: String,
        cancellation: &mut watch::Receiver<bool>,
    ) -> Result<(), DataResetStatus> {
        let (start_offset, max_bytes) = {
            let reader = record.lock().await;
            (reader.start_offset, reader.max_bytes)
        };
        // The charge follows the buffer into the producer, and is released only
        // after the buffer is dropped (including reset, cancellation and expiry).
        let _staging;
        let mut file: Box<dyn tokio::io::AsyncRead + Unpin + Send> = match file {
            ReaderSource::File(file) => {
                _staging = None;
                let mut file = tokio::fs::File::from_std(file);
                file.seek(SeekFrom::Start(start_offset))
                    .await
                    .map_err(|_| DataResetStatus::Source)?;
                Box::new(file)
            }
            ReaderSource::Bytes(mut bytes, staging) => {
                _staging = Some(staging);
                bytes.set_position(start_offset);
                Box::new(bytes)
            }
            ReaderSource::Screen(source) => {
                return self
                    .produce_screen_stream(&record, source, &handle, cancellation)
                    .await;
            }
        };
        let mut buffer = vec![0_u8; self.reader_chunk_size(&handle)];
        let mut offset = 0_u64;
        let mut hasher = Sha256::new();
        while offset < max_bytes {
            if let Err(error) = self.wait_reader_credit(&record, cancellation, false).await {
                return Err(reset_status(error));
            }
            let remaining = usize::try_from((max_bytes - offset).min(buffer.len() as u64))
                .unwrap_or(buffer.len());
            let read = match file.read(&mut buffer[..remaining]).await {
                Ok(0) => break,
                Err(_) => {
                    return Err(DataResetStatus::Source);
                }
                Ok(read) => read,
            };
            self.send_reader_chunk(
                &record,
                &handle,
                cancellation,
                offset,
                buffer[..read].to_vec(),
            )
            .await?;
            hasher.update(&buffer[..read]);
            offset += read as u64;
        }
        if let Err(error) = self.wait_reader_credit(&record, cancellation, true).await {
            return Err(reset_status(error));
        }
        {
            let mut reader = record.lock().await;
            if *cancellation.borrow() || reader.phase != ReaderPhase::Streaming {
                return Err(DataResetStatus::Cancelled);
            }
            reader.digest = Some(ContentDigest {
                algorithm: "sha256".to_owned(),
                value: format!("{:x}", hasher.finalize()),
            });
            reader.phase = ReaderPhase::AwaitingAck;
            reader.last_progress = Instant::now();
        }
        let end = DataFrame {
            session_id: self.inner.session_id.clone(),
            kind: DataFrameKind::End,
            handle: handle.clone(),
            offset,
            payload: Vec::new(),
            reset_status: None,
        };
        tokio::select! {
            biased;
            changed = cancellation.changed() => {
                let _ = changed;
                Err(DataResetStatus::Cancelled)
            }
            result = self.send(end) => result.map_err(|_| DataResetStatus::Internal),
        }
    }

    fn reader_chunk_size(&self, handle: &str) -> usize {
        self.inner
            .max_frame_bytes
            .saturating_sub(
                crate::eip::EIP_DATA_FRAME_HEADER_BYTES
                    + handle.len()
                    + self.inner.session_id.len(),
            )
            .clamp(1, 64 * 1024)
    }

    async fn send_reader_chunk(
        &self,
        record: &Mutex<ReaderRecord>,
        handle: &str,
        cancellation: &mut watch::Receiver<bool>,
        offset: u64,
        payload: Vec<u8>,
    ) -> Result<(), DataResetStatus> {
        let end = offset + payload.len() as u64;
        // Reserve before publication: credit may return before send completes.
        record.lock().await.outstanding.push_back(end);
        let frame = DataFrame {
            session_id: self.inner.session_id.clone(),
            kind: DataFrameKind::Chunk,
            handle: handle.to_owned(),
            offset,
            payload,
            reset_status: None,
        };
        tokio::select! {
            biased;
            _ = cancellation.changed() => return Err(DataResetStatus::Cancelled),
            result = self.send(frame) => result.map_err(|_| DataResetStatus::Internal)?,
        }
        let mut reader = record.lock().await;
        reader.produced = end;
        reader.last_progress = Instant::now();
        Ok(())
    }

    async fn produce_screen_stream(
        &self,
        record: &Arc<Mutex<ReaderRecord>>,
        mut source: ScreenSource,
        handle: &str,
        cancellation: &mut watch::Receiver<bool>,
    ) -> Result<(), DataResetStatus> {
        let mut sequence = 1u64;
        let mut offset = 0;
        let mut next_capture = tokio::time::Instant::now();
        let interval = source.capture.interval;
        let chunk_size = self.reader_chunk_size(handle);
        loop {
            // A slow recipient holds credit on the last frame. Start the next
            // capture only after it drains; skipped ticks do not accumulate.
            self.wait_reader_credit(record, cancellation, true)
                .await
                .map_err(reset_status)?;
            tokio::select! {
                biased;
                _ = cancellation.changed() => return Err(DataResetStatus::Cancelled),
                () = tokio::time::sleep_until(next_capture) => {},
            }
            next_capture = tokio::time::Instant::now() + interval;
            // Join the in-flight native call on teardown so its capture buffers
            // and permits cannot outlive the transfer's cancellation barrier.
            let (returned, frame) = tokio::task::spawn_blocking(move || {
                let frame = source.capture.capture(sequence);
                (source, frame)
            })
            .await
            .map_err(|_| DataResetStatus::Internal)?;
            source = returned;
            // Check cancellation and expiry again before publishing any bytes.
            self.wait_reader_credit(record, cancellation, false)
                .await
                .map_err(reset_status)?;
            let Some(frame) = frame.map_err(|_| DataResetStatus::Source)? else {
                continue;
            };
            let size = frame.header.len() + frame.jpeg.len();
            if size as u64 > self.inner.max_transfer_bytes {
                return Err(DataResetStatus::Limit);
            }
            let mut bytes = Read::chain(frame.header.as_slice(), frame.jpeg.as_slice());
            let mut remaining = size;
            while remaining > 0 {
                self.wait_reader_credit(record, cancellation, false)
                    .await
                    .map_err(reset_status)?;
                let mut chunk = vec![0; remaining.min(chunk_size)];
                bytes
                    .read_exact(&mut chunk)
                    .map_err(|_| DataResetStatus::Internal)?;
                let len = chunk.len();
                self.send_reader_chunk(record, handle, cancellation, offset, chunk)
                    .await?;
                remaining -= len;
                offset += len as u64;
            }
            sequence += 1;
        }
    }

    async fn wait_reader_credit(
        &self,
        record: &Arc<Mutex<ReaderRecord>>,
        cancellation: &mut watch::Receiver<bool>,
        drained: bool,
    ) -> Result<(), TransferError> {
        loop {
            let reader = record.lock().await;
            if *cancellation.borrow() || reader.phase != ReaderPhase::Streaming {
                return Err(TransferError::Cancelled);
            }
            if reader.expired(self.inner.idle_ttl) {
                return Err(TransferError::Expired);
            }
            let blocked = if drained {
                !reader.outstanding.is_empty()
            } else {
                reader.outstanding.len() >= crate::eip::EIP_TRANSFER_WINDOW_CHUNKS
            };
            if !blocked {
                return Ok(());
            }
            let changed = reader.credit_changed.clone();
            let remaining = reader
                .deadline
                .saturating_duration_since(Instant::now())
                .min(
                    self.inner
                        .idle_ttl
                        .saturating_sub(reader.last_progress.elapsed()),
                );
            drop(reader);
            tokio::select! {
                biased;
                _ = cancellation.changed() => return Err(TransferError::Cancelled),
                result = tokio::time::timeout(remaining, changed.notified()) => {
                    if result.is_err() {
                        return Err(TransferError::Timeout);
                    }
                }
            }
        }
    }

    async fn reset_reader(
        &self,
        record: &Arc<Mutex<ReaderRecord>>,
        handle: &str,
        status: DataResetStatus,
    ) {
        let (offset, status) = {
            let mut reader = record.lock().await;
            if matches!(reader.phase, ReaderPhase::Reset | ReaderPhase::Closed) {
                return;
            }
            let status = if reader.phase == ReaderPhase::Expired {
                DataResetStatus::Expired
            } else {
                status
            };
            reader.finish(ReaderPhase::Reset);
            (reader.produced, status)
        };
        self.finalize_reader(record).await;
        if self.session_closed() {
            return;
        }
        let _ = self
            .send(DataFrame {
                session_id: self.inner.session_id.clone(),
                kind: DataFrameKind::Reset,
                handle: handle.to_owned(),
                offset,
                payload: Vec::new(),
                reset_status: Some(status),
            })
            .await;
    }

    async fn handle_writer_frame(
        &self,
        record: Arc<Mutex<WriterRecord>>,
        frame: DataFrame,
    ) -> Result<(), TransferError> {
        let mut writer = record.lock().await;
        if writer.phase == WriterPhase::Aborted {
            // A failed upload is already terminal. Chunks queued before the
            // peer observes RESET must not produce a second RESET or revive it.
            return Ok(());
        }
        let operation_owned = matches!(
            writer.phase,
            WriterPhase::Committing | WriterPhase::Committed | WriterPhase::UnknownOutcome
        );
        if !operation_owned && expired(writer.deadline, writer.last_progress, self.inner.idle_ttl) {
            writer.abort();
            return Err(TransferError::Expired);
        }
        match frame.kind {
            DataFrameKind::Attach if writer.phase == WriterPhase::Open && frame.offset == 0 => {
                writer.attachment = Some(self.track_attachment());
                writer.phase = WriterPhase::Receiving;
                writer.last_progress = Instant::now();
                let handle = writer.handle.clone();
                drop(writer);
                self.send(DataFrame {
                    session_id: self.inner.session_id.clone(),
                    kind: DataFrameKind::Attached,
                    handle,
                    offset: 0,
                    payload: Vec::new(),
                    reset_status: None,
                })
                .await
            }
            DataFrameKind::Chunk
                if writer.phase == WriterPhase::Receiving && frame.offset == writer.transferred =>
            {
                let next = writer
                    .transferred
                    .checked_add(frame.payload.len() as u64)
                    .ok_or(TransferError::Limit)?;
                if next > writer.max_transfer_bytes {
                    writer.abort();
                    return Err(TransferError::Limit);
                }
                writer
                    .candidate
                    .as_mut()
                    .ok_or(TransferError::Internal)?
                    .reserve_bytes(frame.payload.len() as u64)
                    .map_err(map_path_error)?;
                let Some(file) = writer.file.as_mut() else {
                    return Err(TransferError::Internal);
                };
                if file.write_all(&frame.payload).await.is_err() {
                    writer.abort();
                    return Err(TransferError::Source);
                }
                writer.hasher.update(&frame.payload);
                writer.transferred = next;
                writer.last_progress = Instant::now();
                let handle = writer.handle.clone();
                drop(writer);
                self.send(DataFrame {
                    session_id: self.inner.session_id.clone(),
                    kind: DataFrameKind::Credit,
                    handle,
                    offset: next,
                    payload: Vec::new(),
                    reset_status: None,
                })
                .await
            }
            DataFrameKind::End
                if writer.phase == WriterPhase::Receiving && frame.offset == writer.transferred =>
            {
                let Some(file) = writer.file.as_mut() else {
                    return Err(TransferError::Internal);
                };
                file.flush().await.map_err(|_| TransferError::Source)?;
                file.sync_all().await.map_err(|_| TransferError::Source)?;
                let digest = ContentDigest {
                    algorithm: "sha256".to_owned(),
                    value: format!("{:x}", writer.hasher.clone().finalize()),
                };
                writer.digest = Some(digest);
                writer.phase = WriterPhase::Sealed;
                writer.attachment = None;
                writer.last_progress = Instant::now();
                let handle = writer.handle.clone();
                let offset = writer.transferred;
                drop(writer);
                self.send(DataFrame {
                    session_id: self.inner.session_id.clone(),
                    kind: DataFrameKind::EndAck,
                    handle,
                    offset,
                    payload: Vec::new(),
                    reset_status: None,
                })
                .await
            }
            DataFrameKind::Reset if operation_owned => Ok(()),
            DataFrameKind::Reset => {
                writer.abort();
                self.discard_writer_candidate(&mut writer)?;
                let handle = writer.handle.clone();
                let offset = writer.transferred;
                drop(writer);
                self.mark_terminal(&handle);
                self.send(DataFrame {
                    session_id: self.inner.session_id.clone(),
                    kind: DataFrameKind::Reset,
                    handle,
                    offset,
                    payload: Vec::new(),
                    reset_status: frame.reset_status.or(Some(DataResetStatus::Cancelled)),
                })
                .await
            }
            _ => Err(TransferError::Protocol),
        }
    }

    fn track_producer(&self, producing: Arc<AtomicBool>) -> ProducerGuard {
        producing.store(true, Ordering::Release);
        self.inner.active_producers.fetch_add(1, Ordering::AcqRel);
        ProducerGuard {
            inner: Arc::clone(&self.inner),
            producing,
        }
    }

    async fn wait_for_reader(&self, producing: &AtomicBool) {
        while producing.load(Ordering::Acquire) {
            let notified = self.inner.producers_idle.notified();
            if !producing.load(Ordering::Acquire) {
                return;
            }
            notified.await;
        }
    }

    async fn finalize_reader(&self, record: &Mutex<ReaderRecord>) {
        let mut reader = record.lock().await;
        if !matches!(reader.phase, ReaderPhase::Reset | ReaderPhase::Closed)
            || reader.producing.load(Ordering::Acquire)
        {
            return;
        }
        reader.file.take();
        if let Some(capacity) = &mut reader.capacity {
            capacity.active.take();
        }
        let mut state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        if state.records.contains_key(&reader.handle) {
            state
                .terminal_access
                .entry(reader.handle.clone())
                .or_insert_with(Instant::now);
        }
    }

    async fn wait_for_producers(&self) {
        while self.inner.active_producers.load(Ordering::Acquire) != 0 {
            let notified = self.inner.producers_idle.notified();
            if self.inner.active_producers.load(Ordering::Acquire) == 0 {
                return;
            }
            notified.await;
        }
    }

    fn session_closed(&self) -> bool {
        self.inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .session_closed
    }

    async fn send(&self, frame: DataFrame) -> Result<(), TransferError> {
        let sender = self
            .inner
            .outbound
            .lock()
            .unwrap_or_else(PoisonError::into_inner)
            .clone()
            .ok_or(TransferError::Internal)?;
        sender
            .send(frame)
            .await
            .map_err(|_| TransferError::Internal)
    }

    async fn reset_record(&self, record: &TransferRecord) {
        match record {
            TransferRecord::Reader(reader) => {
                let producing = {
                    let mut reader = reader.lock().await;
                    if reader.phase != ReaderPhase::Closed {
                        reader.cancellation.send_replace(true);
                        reader.finish(ReaderPhase::Reset);
                    }
                    reader.producing.clone()
                };
                // The dispatcher publishes the error RESET only after cleanup settles.
                self.wait_for_reader(&producing).await;
                self.finalize_reader(reader).await;
            }
            TransferRecord::Writer(writer) => {
                let handle = {
                    let mut writer = writer.lock().await;
                    if matches!(
                        writer.phase,
                        WriterPhase::Committing
                            | WriterPhase::Committed
                            | WriterPhase::UnknownOutcome
                    ) {
                        return;
                    }
                    writer.abort();
                    let _ = self.discard_writer_candidate(&mut writer);
                    writer.handle.clone()
                };
                self.mark_terminal(&handle);
            }
        }
    }

    pub(crate) async fn expire(&self) {
        let records = {
            let state = self
                .inner
                .state
                .lock()
                .unwrap_or_else(PoisonError::into_inner);
            state
                .records
                .iter()
                .filter(|(handle, _)| !state.terminal_access.contains_key(*handle))
                .map(|(_, record)| record.clone())
                .collect::<Vec<_>>()
        };
        for record in records {
            match record {
                TransferRecord::Reader(reader) => {
                    let terminal = {
                        let Ok(mut reader) = reader.try_lock() else {
                            continue;
                        };
                        if matches!(reader.phase, ReaderPhase::Closed | ReaderPhase::Reset) {
                            Some(reader.handle.clone())
                        } else if !reader.expired(self.inner.idle_ttl) {
                            None
                        } else {
                            reader.cancellation.send_replace(true);
                            // The producer or a later peer RESET still owns terminal publication.
                            // Marking Reset here would silently suppress both paths.
                            reader.finish(ReaderPhase::Expired);
                            Some(reader.handle.clone())
                        }
                    };
                    if let Some(handle) = terminal {
                        self.mark_terminal(&handle);
                    }
                }
                TransferRecord::Writer(writer) => {
                    let terminal = {
                        let Ok(mut writer) = writer.try_lock() else {
                            continue;
                        };
                        if writer.phase == WriterPhase::Aborted {
                            let _ = self.discard_writer_candidate(&mut writer);
                            Some(writer.handle.clone())
                        } else if matches!(
                            writer.phase,
                            WriterPhase::Committed | WriterPhase::UnknownOutcome
                        ) {
                            Some(writer.handle.clone())
                        } else if writer.phase == WriterPhase::Committing
                            || !expired(writer.deadline, writer.last_progress, self.inner.idle_ttl)
                        {
                            None
                        } else {
                            writer.abort();
                            let _ = self.discard_writer_candidate(&mut writer);
                            Some(writer.handle.clone())
                        }
                    };
                    if let Some(handle) = terminal {
                        self.mark_terminal(&handle);
                    }
                }
            }
        }
    }

    pub(crate) fn has_active_slot(&self, screen_stream: bool) -> bool {
        let state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        let active = state.records.len() - state.terminal_access.len() + state.reservations;
        !state.session_closed
            && active < self.inner.max_active
            && self.inner.capacity.has_active_slot()
            && (!screen_stream
                || (self.inner.screen_stream_slot.available_permits() > 0
                    && SCREEN_STREAM_SLOTS.available_permits() > 0))
    }

    pub(crate) fn needs_local_record(&self) -> bool {
        let state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        state.records.len() + state.reservations >= self.inner.max_records
    }

    /// Only the Session's exclusive history gate may remove terminal selectors.
    pub(crate) fn collect(&self) {
        let mut state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        state.prune(Instant::now(), self.inner.terminal_ttl);
    }

    pub(crate) fn reclaim_record(&self) -> bool {
        let mut state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        state.reclaim_terminal()
    }

    fn discard_writer_candidate(&self, writer: &mut WriterRecord) -> Result<(), TransferError> {
        writer.file.take();
        if let Some(candidate) = writer.candidate.as_mut() {
            candidate
                .delete()
                .map_err(|_| TransferError::CleanupFailed)?;
        }
        writer.candidate.take();
        Ok(())
    }

    #[cfg(test)]
    fn operation_timeout(&self, requested_ms: Option<u64>) -> Result<Duration, TransferError> {
        let requested = requested_ms
            .map(Duration::from_millis)
            .unwrap_or(self.inner.max_operation_duration);
        if requested.is_zero() {
            return Err(TransferError::Timeout);
        }
        Ok(requested.min(self.inner.max_operation_duration))
    }

    fn transfer_deadline(
        &self,
        requested_ms: Option<u64>,
    ) -> Result<(Instant, Duration), TransferError> {
        let requested = requested_ms
            .map(Duration::from_millis)
            .unwrap_or(self.inner.max_duration)
            .min(self.inner.max_duration);
        if requested.is_zero() {
            return Err(TransferError::Expired);
        }
        let deadline = Instant::now()
            .checked_add(requested)
            .ok_or(TransferError::Internal)?;
        Ok((deadline, requested))
    }

    #[cfg(test)]
    fn reserve_record(&self) -> Result<TransferReservation, TransferError> {
        self.reserve_record_for(None)
    }

    pub(crate) fn reserve_record_for(
        &self,
        route_generation: Option<u64>,
    ) -> Result<TransferReservation, TransferError> {
        let mut state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        if state.session_closed
            || route_generation.is_some_and(|expected| expected != state.route_generation)
        {
            return Err(TransferError::SessionClosed);
        }
        let terminal = state.terminal_access.len();
        let active = state
            .records
            .len()
            .saturating_sub(terminal)
            .saturating_add(state.reservations);
        if active >= self.inner.max_active {
            return Err(TransferError::Busy);
        }
        if state.records.len().saturating_add(state.reservations) >= self.inner.max_records {
            return Err(TransferError::Busy);
        }
        let capacity = self.inner.capacity.reserve().ok_or(TransferError::Busy)?;
        state.reservations = state
            .reservations
            .checked_add(1)
            .ok_or(TransferError::Internal)?;
        Ok(TransferReservation {
            registry: self.clone(),
            route_generation: state.route_generation,
            capacity: Some(capacity),
            active: true,
        })
    }

    fn record(&self, handle: &str) -> Result<TransferRecord, TransferError> {
        let mut state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        if state.detached_handles.contains(handle) {
            return Err(TransferError::InvalidHandle);
        }
        let record = state
            .records
            .get(handle)
            .cloned()
            .ok_or(TransferError::InvalidHandle)?;
        if let Some(access) = state.terminal_access.get_mut(handle) {
            *access = Instant::now();
        }
        Ok(record)
    }

    fn mark_terminal(&self, handle: &str) {
        let mut state = self
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        let reclaimable = match state.records.get(handle) {
            Some(TransferRecord::Writer(writer)) => writer.try_lock().is_ok_and(|mut writer| {
                let terminal = writer.candidate.is_none()
                    && matches!(
                        writer.phase,
                        WriterPhase::Committed | WriterPhase::UnknownOutcome | WriterPhase::Aborted
                    );
                if terminal && let Some(capacity) = &mut writer.capacity {
                    capacity.active.take();
                }
                terminal
            }),
            Some(TransferRecord::Reader(reader)) => reader.try_lock().is_ok_and(|mut reader| {
                let terminal = matches!(
                    reader.phase,
                    ReaderPhase::Closed | ReaderPhase::Reset | ReaderPhase::Expired
                ) && !reader.producing.load(Ordering::Acquire);
                if terminal {
                    // Expired, never-attached readers still own their source.
                    // Terminal history retains evidence, not buffers or files.
                    reader.file.take();
                    if let Some(capacity) = &mut reader.capacity {
                        capacity.active.take();
                    }
                }
                terminal
            }),
            None => false,
        };
        if reclaimable {
            state
                .terminal_access
                .entry(handle.to_owned())
                .or_insert_with(Instant::now);
        }
    }
}

impl TransferReservation {
    fn insert(self, handle: String, record: TransferRecord) -> Result<(), TransferError> {
        self.insert_with(handle, record, &|| None, || ())
    }

    fn insert_with<T>(
        mut self,
        handle: String,
        record: TransferRecord,
        interrupted: &dyn Fn() -> Option<OperationInterruption>,
        publish: impl FnOnce() -> T,
    ) -> Result<T, TransferError> {
        match &record {
            TransferRecord::Reader(reader) => {
                reader
                    .try_lock()
                    .map_err(|_| TransferError::Internal)?
                    .capacity = self.capacity.take()
            }
            TransferRecord::Writer(writer) => {
                writer
                    .try_lock()
                    .map_err(|_| TransferError::Internal)?
                    .capacity = self.capacity.take()
            }
        }
        let mut state = self
            .registry
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        if state.session_closed || state.route_generation != self.route_generation {
            return Err(TransferError::SessionClosed);
        }
        if state.records.contains_key(&handle) {
            return Err(TransferError::Conflict);
        }
        check_screen_interruption(interrupted())?;
        state.reservations = state
            .reservations
            .checked_sub(1)
            .expect("active transfer reservation is consumed exactly once");
        state.records.insert(handle, record);
        self.active = false;
        Ok(publish())
    }
}

impl Drop for TransferReservation {
    fn drop(&mut self) {
        if !self.active {
            return;
        }
        let mut state = self
            .registry
            .inner
            .state
            .lock()
            .unwrap_or_else(PoisonError::into_inner);
        state.reservations = state
            .reservations
            .checked_sub(1)
            .expect("active transfer reservation is released exactly once");
    }
}

impl WriterCommit {
    pub(crate) async fn execute(
        self,
        operations: OperationLedger,
        operation_id: String,
    ) -> Result<WriterCommitOutput, TransferError> {
        let registry = self.registry.clone();
        let record = Arc::clone(&self.record);
        let handle = self.handle.clone();
        match tokio::task::spawn_blocking(move || {
            let result = self.execute_sync(&operations, &operation_id);
            {
                let mut writer = record.blocking_lock();
                writer.phase = match &result {
                    Ok(_) => WriterPhase::Committed,
                    Err(TransferError::UnknownOutcome) => WriterPhase::UnknownOutcome,
                    Err(_) => WriterPhase::Aborted,
                };
            }
            registry.mark_terminal(&handle);
            result
        })
        .await
        {
            Ok(result) => result,
            Err(_) => Err(TransferError::Internal),
        }
    }

    fn execute_sync(
        mut self,
        operations: &OperationLedger,
        operation_id: &str,
    ) -> Result<WriterCommitOutput, TransferError> {
        check_operation(operations, operation_id)?;
        let expected_size = self
            .prefix_bytes
            .checked_add(self.transferred)
            .ok_or(TransferError::Limit)?;
        if let Some(executable) = self.executable {
            set_executable(&self.candidate.file, executable).map_err(|_| TransferError::Denied)?;
        }
        if !self
            .candidate
            .verify_complete(expected_size)
            .map_err(|_| TransferError::Source)?
        {
            return Err(TransferError::IntegrityMismatch);
        }
        self.candidate
            .file
            .seek(SeekFrom::Start(0))
            .map_err(|_| TransferError::Source)?;
        if self.mode == FileWriteMode::Append {
            let expected_prefix = self
                .prefix_digest
                .as_ref()
                .ok_or(TransferError::IntegrityMismatch)?;
            if expected_prefix.algorithm != "sha256"
                || hash_exact(
                    &mut self.candidate.file,
                    self.prefix_bytes,
                    operations,
                    operation_id,
                )? != expected_prefix.value
            {
                return Err(TransferError::IntegrityMismatch);
            }
        } else if self.prefix_bytes != 0 || self.prefix_digest.is_some() {
            return Err(TransferError::IntegrityMismatch);
        }
        if self.transfer_digest.algorithm != "sha256"
            || hash_exact(
                &mut self.candidate.file,
                self.transferred,
                operations,
                operation_id,
            )? != self.transfer_digest.value
        {
            return Err(TransferError::IntegrityMismatch);
        }
        check_operation(operations, operation_id)?;
        let filesystem = Arc::clone(self.candidate.filesystem());
        let current = observe_destination(&filesystem, &self.path)?;
        validate_commit_mode(self.mode, current.as_ref())?;
        check_operation(operations, operation_id)?;
        let replace = match self.mode {
            FileWriteMode::Create => false,
            FileWriteMode::Replace | FileWriteMode::Append | FileWriteMode::Upsert => true,
        };
        filesystem
            .publish_candidate(&mut self.candidate, &self.path, replace)
            .map_err(map_path_error)?;
        let opened = filesystem
            .open_regular(&self.path)
            .map_err(|_| TransferError::UnknownOutcome)?;
        Ok(WriterCommitOutput {
            info: file_info(&self.path, &opened.metadata),
            transferred_bytes: self.transferred,
            transfer_digest: self.transfer_digest.clone(),
        })
    }
}

impl TransferState {
    fn unobserved(&self, handle: &str) -> bool {
        match self.records.get(handle) {
            Some(TransferRecord::Reader(reader)) => Arc::strong_count(reader) == 1,
            Some(TransferRecord::Writer(writer)) => Arc::strong_count(writer) == 1,
            None => false,
        }
    }

    fn prune(&mut self, now: Instant, ttl: Duration) {
        let expired: Vec<_> = self
            .terminal_access
            .iter()
            .filter(|(handle, access)| {
                now.duration_since(**access) >= ttl && self.unobserved(handle)
            })
            .map(|(handle, _)| handle.clone())
            .collect();
        for handle in expired {
            self.records.remove(&handle);
            self.detached_handles.remove(&handle);
            self.terminal_access.remove(&handle);
        }
    }

    fn reclaim_terminal(&mut self) -> bool {
        let Some(handle) = self
            .terminal_access
            .iter()
            .filter(|(handle, _)| self.unobserved(handle))
            .min_by_key(|(_, access)| *access)
            .map(|(handle, _)| handle.clone())
        else {
            return false;
        };
        self.terminal_access.remove(&handle);
        self.detached_handles.remove(&handle);
        self.records.remove(&handle);
        true
    }
}

fn hash_exact(
    file: &mut std::fs::File,
    mut remaining: u64,
    operations: &OperationLedger,
    operation_id: &str,
) -> Result<String, TransferError> {
    let mut hasher = Sha256::new();
    let mut buffer = [0_u8; 64 * 1024];
    while remaining > 0 {
        check_operation(operations, operation_id)?;
        let limit = usize::try_from(remaining.min(buffer.len() as u64)).unwrap_or(buffer.len());
        let read = file
            .read(&mut buffer[..limit])
            .map_err(|_| TransferError::Source)?;
        if read == 0 {
            return Err(TransferError::IntegrityMismatch);
        }
        hasher.update(&buffer[..read]);
        remaining -= read as u64;
    }
    Ok(format!("{:x}", hasher.finalize()))
}

fn check_operation(operations: &OperationLedger, operation_id: &str) -> Result<(), TransferError> {
    match operations.interruption(operation_id) {
        Some(OperationInterruption::Cancelled) => Err(TransferError::Cancelled),
        Some(OperationInterruption::TimedOut) => Err(TransferError::Timeout),
        None => Ok(()),
    }
}

fn validate_open_mode(
    mode: FileWriteMode,
    current: Option<&std::fs::Metadata>,
) -> Result<(), TransferError> {
    match mode {
        FileWriteMode::Create if current.is_some() => Err(TransferError::Conflict),
        FileWriteMode::Replace | FileWriteMode::Append if current.is_none() => {
            Err(TransferError::NotFound)
        }
        _ => Ok(()),
    }
}

fn validate_commit_mode(
    mode: FileWriteMode,
    current: Option<&std::fs::Metadata>,
) -> Result<(), TransferError> {
    match mode {
        FileWriteMode::Create if current.is_some() => Err(TransferError::Conflict),
        FileWriteMode::Replace | FileWriteMode::Append if current.is_none() => {
            Err(TransferError::Conflict)
        }
        _ => Ok(()),
    }
}

fn observe_destination(
    filesystem: &Arc<DeviceFilesystem>,
    path: &EIPPath,
) -> Result<Option<std::fs::Metadata>, TransferError> {
    match filesystem.metadata(path, false) {
        Ok(metadata) if metadata.file_type().is_symlink() => return Err(TransferError::Denied),
        Ok(metadata) if !metadata.is_file() => return Err(TransferError::Denied),
        Ok(_) => {}
        Err(PathError::NotFound) => return Ok(None),
        Err(error) => return Err(map_path_error(error)),
    }
    let opened = filesystem.open_regular(path).map_err(map_path_error)?;
    Ok(Some(opened.metadata))
}

pub(crate) fn file_info(path: &EIPPath, metadata: &std::fs::Metadata) -> FileInfo {
    let kind = if metadata.is_file() {
        FileKind::File
    } else if metadata.is_dir() {
        FileKind::Directory
    } else if metadata.file_type().is_symlink() {
        FileKind::Symlink
    } else {
        FileKind::Other
    };
    FileInfo {
        path: path.clone(),
        kind,
        size_bytes: metadata.is_file().then_some(metadata.len()),
        modified_at: metadata.modified().ok().map(chrono::DateTime::from),
        executable: executable(metadata),
    }
}

#[cfg(unix)]
fn executable(metadata: &std::fs::Metadata) -> Option<bool> {
    use std::os::unix::fs::PermissionsExt;
    metadata
        .is_file()
        .then(|| metadata.permissions().mode() & 0o111 != 0)
}

#[cfg(not(unix))]
fn executable(metadata: &std::fs::Metadata) -> Option<bool> {
    metadata.is_file().then_some(false)
}

#[cfg(unix)]
fn set_executable(file: &std::fs::File, executable: bool) -> std::io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    let mut permissions = file.metadata()?.permissions();
    let mut mode = permissions.mode();
    mode = if executable {
        mode | 0o100
    } else {
        mode & !0o111
    };
    permissions.set_mode(mode);
    file.set_permissions(permissions)
}

#[cfg(not(unix))]
fn set_executable(_file: &std::fs::File, executable: bool) -> std::io::Result<()> {
    if executable {
        Err(std::io::Error::new(
            std::io::ErrorKind::Unsupported,
            "executable bits are unsupported",
        ))
    } else {
        Ok(())
    }
}

#[cfg(unix)]
fn set_permissions_from(file: &std::fs::File, metadata: &std::fs::Metadata) -> std::io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    file.set_permissions(std::fs::Permissions::from_mode(
        metadata.permissions().mode() & 0o777,
    ))
}

#[cfg(not(unix))]
fn set_permissions_from(
    _file: &std::fs::File,
    _metadata: &std::fs::Metadata,
) -> std::io::Result<()> {
    Ok(())
}

fn check_screen_interruption(
    interruption: Option<OperationInterruption>,
) -> Result<(), TransferError> {
    match interruption {
        Some(OperationInterruption::Cancelled) => Err(TransferError::Cancelled),
        Some(OperationInterruption::TimedOut) => Err(TransferError::Timeout),
        None => Ok(()),
    }
}

fn display_expiry(duration: Duration) -> Result<chrono::DateTime<chrono::Utc>, TransferError> {
    let duration = chrono::Duration::from_std(duration).map_err(|_| TransferError::Internal)?;
    chrono::Utc::now()
        .checked_add_signed(duration)
        .ok_or(TransferError::Internal)
}

fn expired(absolute: Instant, last_progress: Instant, idle_ttl: Duration) -> bool {
    absolute <= Instant::now() || last_progress.elapsed() >= idle_ttl
}

fn map_path_error(error: PathError) -> TransferError {
    match error {
        PathError::Invalid => TransferError::Protocol,
        PathError::Denied | PathError::NotRegular => TransferError::Denied,
        PathError::NotFound => TransferError::NotFound,
        PathError::AlreadyExists => TransferError::Conflict,
        PathError::Quota => TransferError::Quota,
        PathError::Unsupported => TransferError::Unsupported,
        PathError::UnknownOutcome => TransferError::UnknownOutcome,
        PathError::Io => TransferError::Source,
        PathError::Internal => TransferError::Internal,
    }
}

fn map_ledger_error(_error: LedgerError) -> TransferError {
    TransferError::Internal
}

#[cfg(test)]
mod tests {
    use std::{fs, path::PathBuf, sync::atomic::Ordering, time::Duration};

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    use std::io::{Seek, Write};

    use sha2::{Digest, Sha256};
    use tokio::sync::mpsc;

    use crate::{
        config::Config,
        eip::{
            DataFrame, DataFrameKind, DataResetStatus, EIPCallContext, EIPPath, FileByteRange,
            FileReaderOpenParams, FileWriteMode, FileWriterOpenParams,
        },
        filesystem::DeviceFilesystem,
        operation::random_selector,
    };
    #[cfg(any(target_os = "linux", target_os = "macos"))]
    use crate::{eip::FileWriterCommitParams, operation::OperationLedger};

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    use super::{ContentDigest, FileWriterAbortStatus, WriterPhase};
    use super::{TransferError, TransferRecord, TransferRegistry};

    struct TempTree(PathBuf);

    impl TempTree {
        fn new() -> Self {
            let path = std::env::temp_dir().join(
                random_selector("a13n-envd-transfer-test").expect("random temporary directory"),
            );
            fs::create_dir(&path).expect("creates temporary directory");
            Self(path)
        }

        fn child(&self, name: &str) -> PathBuf {
            self.0.join(name)
        }
    }

    impl Drop for TempTree {
        fn drop(&mut self) {
            let _ = fs::remove_dir_all(&self.0);
        }
    }

    fn context(operation_id: &str) -> EIPCallContext {
        EIPCallContext {
            operation_id: operation_id.to_owned(),
            timeout_ms: None,
        }
    }

    fn path(tree: &TempTree, value: &str) -> EIPPath {
        EIPPath {
            path: crate::device_path::from_native(
                &tree.child("native").join(value.trim_start_matches('/')),
            )
            .unwrap(),
        }
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    fn candidate_count(tree: &TempTree) -> usize {
        fs::read_dir(tree.child("native"))
            .expect("lists native root")
            .filter_map(Result::ok)
            .filter(|entry| {
                entry
                    .file_name()
                    .to_string_lossy()
                    .starts_with(".eip-stage-")
            })
            .count()
    }

    fn setup(
        idle_ttl_ms: u64,
    ) -> (
        TempTree,
        Config,
        std::sync::Arc<DeviceFilesystem>,
        TransferRegistry,
        mpsc::Receiver<DataFrame>,
    ) {
        let tree = TempTree::new();
        let native_root = tree.child("native");
        fs::create_dir(&native_root).expect("creates native root");
        let mut config = Config::for_test("env-transfer-test");
        config.limits.max_staged_file_objects = 1;
        config.limits.max_concurrent_file_transfers = 1;
        config.limits.file_transfer_idle_ttl_ms = idle_ttl_ms;
        config.limits.max_file_bytes = 1024 * 1024;
        let filesystem = DeviceFilesystem::new(&config).expect("filesystem");
        let transfers = TransferRegistry::new(
            &config,
            "session-test".to_owned(),
            crate::operation::ShortIdAllocator::for_generation(1),
            crate::capacity::DeviceCapacity::new(&config.limits).transfers,
        )
        .expect("initializes transfer registry");
        let (sender, receiver) = mpsc::channel(16);
        transfers.attach(sender).expect("begins transfer session");
        (tree, config, filesystem, transfers, receiver)
    }

    #[cfg(not(all(
        feature = "desktop",
        any(target_os = "linux", target_os = "macos", target_os = "windows")
    )))]
    #[tokio::test]
    async fn expired_screen_operation_does_not_publish_or_hold_its_slot() {
        let (_tree, _config, _filesystem, transfers, _outbound) = setup(60_000);
        let checks = std::cell::Cell::new(0);
        let result = transfers
            .open_screen_stream(
                transfers.route_generation().unwrap(),
                super::ScreenCapture {
                    interval: Duration::from_secs(1),
                },
                || {
                    checks.set(checks.get() + 1);
                    (checks.get() > 1).then_some(super::OperationInterruption::TimedOut)
                },
            )
            .await;
        assert!(matches!(result, Err(TransferError::Timeout)));
        let reader = transfers
            .open_screen_stream(
                transfers.route_generation().unwrap(),
                super::ScreenCapture {
                    interval: Duration::from_secs(1),
                },
                || None,
            )
            .await
            .unwrap();
        assert_eq!(transfers.active_count(), Some(1));
        assert!(!transfers.work_active());
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".into(),
                kind: DataFrameKind::Attach,
                handle: reader.0.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .unwrap();
        // An attached stream needs no captured frame or outstanding credit.
        assert_eq!(transfers.active_count(), Some(1));
        assert!(transfers.work_active());
        transfers.close_screen_stream(&reader).await.unwrap();
        assert_eq!(transfers.active_count(), Some(0));
        assert!(!transfers.work_active());
    }

    #[cfg(not(all(
        feature = "desktop",
        any(target_os = "linux", target_os = "macos", target_os = "windows")
    )))]
    #[tokio::test]
    async fn screen_geometry_finishing_after_takeover_cannot_publish() {
        let (_tree, _config, _filesystem, transfers, _outbound) = setup(60_000);
        let capture = || super::ScreenCapture {
            interval: Duration::from_secs(1),
        };
        let (started, capturing) = tokio::sync::oneshot::channel();
        let (release, captured) = tokio::sync::oneshot::channel();
        let old_registry = transfers.clone();
        let old_open = tokio::spawn(async move {
            let old_generation = old_registry.route_generation().unwrap();
            started.send(()).unwrap();
            captured.await.unwrap();
            old_registry
                .open_screen_stream(old_generation, capture(), || None)
                .await
        });
        capturing.await.unwrap();
        transfers.detach().await;
        assert!(matches!(
            transfers.route_generation(),
            Err(TransferError::SessionClosed)
        ));
        let (route, _outbound) = mpsc::channel(16);
        transfers.attach(route).unwrap();
        release.send(()).unwrap();
        assert!(matches!(
            old_open.await.unwrap(),
            Err(TransferError::SessionClosed)
        ));
        let reader = transfers
            .open_screen_stream(transfers.route_generation().unwrap(), capture(), || None)
            .await
            .unwrap();
        transfers.close_screen_stream(&reader).await.unwrap();
    }

    #[tokio::test]
    async fn image_reader_uses_shared_quota_integrity_and_cleanup() {
        let (_tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
        let bytes = b"immutable screen image".to_vec();
        let staging = filesystem.reserve_staging(1024).unwrap();
        let (reader, _) = transfers
            .open_image_reader(bytes.clone(), staging)
            .await
            .unwrap();
        assert_eq!(filesystem.staging_usage(), (bytes.len() as u64, 1));
        assert!(reader.0.starts_with("screen-"));
        assert!(matches!(
            transfers
                .open_image_reader(vec![1], filesystem.reserve_staging(1).unwrap())
                .await,
            Err(TransferError::Busy)
        ));
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Attach,
                handle: reader.0.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .unwrap();
        assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Attached);
        let mut received = Vec::new();
        loop {
            let frame = outbound.recv().await.unwrap();
            match frame.kind {
                DataFrameKind::Chunk => {
                    assert_eq!(frame.offset, received.len() as u64);
                    received.extend(frame.payload);
                    transfers
                        .handle_frame(DataFrame {
                            session_id: "session-test".to_owned(),
                            kind: DataFrameKind::Credit,
                            handle: reader.0.clone(),
                            offset: received.len() as u64,
                            payload: Vec::new(),
                            reset_status: None,
                        })
                        .await
                        .unwrap();
                }
                DataFrameKind::End => {
                    assert_eq!(frame.offset, bytes.len() as u64);
                    break;
                }
                other => panic!("unexpected image frame: {other:?}"),
            }
        }
        assert_eq!(received, bytes);
        let completion = transfers.close_reader(&reader).await.unwrap().completion;
        assert_eq!(completion.produced_bytes, bytes.len() as u64);
        assert_eq!(
            completion.digest.value,
            format!("{:x}", Sha256::digest(&bytes))
        );
        assert_eq!(filesystem.staging_usage(), (0, 0));
        let (next, _) = transfers
            .open_image_reader(vec![1], filesystem.reserve_staging(1).unwrap())
            .await
            .unwrap();
        transfers.close_session().await;
        assert!(transfers.close_reader(&next).await.is_err());
        assert_eq!(filesystem.staging_usage(), (0, 0));
    }

    #[tokio::test]
    async fn images_share_session_and_device_staging_bytes_with_files() {
        let (tree, mut config, _, _, _) = setup(60_000);
        config.limits.max_staged_file_bytes = 10;
        config.limits.max_device_staged_file_bytes = 15;
        config.limits.max_staged_file_objects = 4;
        config.limits.max_concurrent_file_transfers = 4;
        let device = DeviceFilesystem::new(&config).unwrap();
        let first = device.for_session();
        let second = device.for_session();
        let transfers = TransferRegistry::new(
            &config,
            "session-test".into(),
            crate::operation::ShortIdAllocator::for_generation(1),
            crate::capacity::DeviceCapacity::new(&config.limits).transfers,
        )
        .unwrap();
        let (sender, _receiver) = mpsc::channel(16);
        transfers.attach(sender).unwrap();
        let (reader, _) = transfers
            .open_image_reader(vec![1; 6], first.reserve_staging(10).unwrap())
            .await
            .unwrap();
        assert_eq!(first.staging_usage(), (6, 1));
        assert!(first.reserve_staging(5).is_err());
        let sibling = second.reserve_staging(9).unwrap();
        assert_eq!(device.staging_usage(), (15, 2));
        assert!(first.reserve_staging(1).is_err());
        drop(sibling);
        // A real file writer uses the same Session quota, not an image-only pool.
        let writer = transfers
            .open_writer(
                &first,
                &FileWriterOpenParams {
                    context: context("file-quota"),
                    path: path(&tree, "quota.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .unwrap();
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".into(),
                kind: DataFrameKind::Attach,
                handle: writer.writer.0.clone(),
                offset: 0,
                payload: vec![],
                reset_status: None,
            })
            .await
            .unwrap();
        let frame = DataFrame {
            session_id: "session-test".into(),
            kind: DataFrameKind::Chunk,
            handle: writer.writer.0.clone(),
            offset: 0,
            payload: vec![2; 5],
            reset_status: None,
        };
        assert_eq!(
            transfers.handle_frame(frame).await.unwrap_err(),
            TransferError::Quota
        );
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".into(),
                kind: DataFrameKind::Reset,
                handle: reader.0,
                offset: 0,
                payload: vec![],
                reset_status: Some(DataResetStatus::Cancelled),
            })
            .await
            .unwrap();
        assert_eq!(first.staging_usage().0, 0);
        transfers.close_session().await;
        assert_eq!(device.staging_usage(), (0, 0));
    }

    #[tokio::test]
    async fn image_staging_rolls_back_failed_publication_and_expires_unread_bytes() {
        let (_, _, device, transfers, _) = setup(1);
        let filesystem = device.for_session();
        assert!(matches!(
            transfers
                .open_image_reader(vec![1; 2], filesystem.reserve_staging(1).unwrap())
                .await,
            Err(TransferError::Quota)
        ));
        assert_eq!(device.staging_usage(), (0, 0));
        transfers
            .open_image_reader(vec![1], filesystem.reserve_staging(1).unwrap())
            .await
            .unwrap();
        assert_eq!(device.staging_usage(), (1, 1));
        assert!(filesystem.reserve_staging(1).is_err());
        tokio::time::sleep(Duration::from_millis(5)).await;
        transfers.expire().await;
        assert_eq!(device.staging_usage(), (0, 0));
    }

    #[tokio::test]
    async fn transfer_reservation_is_atomic_and_rolls_back_on_drop() {
        let (_tree, _config, _filesystem, transfers, _outbound) = setup(60_000);
        let reservation = transfers.reserve_record().expect("reserves transfer slot");
        assert_eq!(transfers.inner.state.lock().unwrap().reservations, 1);
        assert!(matches!(
            transfers.reserve_record(),
            Err(TransferError::Busy)
        ));

        drop(reservation);
        assert_eq!(transfers.inner.state.lock().unwrap().reservations, 0);
        let replacement = transfers
            .reserve_record()
            .expect("released reservation admits later work");
        drop(replacement);
        assert_eq!(transfers.inner.state.lock().unwrap().reservations, 0);
    }

    #[tokio::test]
    async fn attach_fences_a_reservation_from_the_previous_route() {
        let (_, _, device, transfers, _) = setup(60_000);
        let filesystem = device.for_session();
        let (reader, _) = transfers
            .open_image_reader(vec![1], filesystem.reserve_staging(1).unwrap())
            .await
            .unwrap();
        let stale_record = transfers.record(&reader.0).unwrap();
        transfers.detach().await;
        let (first, _first_rx) = mpsc::channel(8);
        transfers.attach(first).unwrap();
        let reservation = transfers.reserve_record().unwrap();
        transfers.detach().await;
        let (second, _second_rx) = mpsc::channel(8);
        transfers
            .attach(second)
            .expect("an old native open must not strand the new route");
        assert!(matches!(
            reservation.insert(reader.0.clone(), stale_record),
            Err(TransferError::SessionClosed)
        ));
        assert!(transfers.record(&reader.0).is_err());
        assert_eq!(transfers.inner.state.lock().unwrap().reservations, 0);
        transfers
            .open_image_reader(vec![2], filesystem.reserve_staging(1).unwrap())
            .await
            .unwrap();
    }

    #[tokio::test]
    async fn stale_image_publication_does_not_commit_observation_geometry() {
        let (_, _, device, transfers, _) = setup(60_000);
        let filesystem = device.for_session();
        let reservation = transfers.reserve_record().unwrap();
        transfers.detach().await;
        let (outbound, _receiver) = mpsc::channel(8);
        transfers.attach(outbound).unwrap();
        assert!(matches!(
            transfers.publish_image_reader(
                reservation,
                vec![1],
                filesystem.reserve_staging(1).unwrap(),
                &|| None,
                || panic!("geometry published for an old route")
            ),
            Err(TransferError::SessionClosed)
        ));
        let (_, _, published) = transfers
            .publish_image_reader(
                transfers.reserve_record().unwrap(),
                vec![2],
                filesystem.reserve_staging(1).unwrap(),
                &|| None,
                || "new basis",
            )
            .unwrap();
        assert_eq!(published, "new basis");
    }

    #[tokio::test]
    async fn reader_reset_joins_only_its_producer_and_releases_capacity_before_ack() {
        assert_reader_reset_barrier(false).await;
    }

    #[tokio::test]
    async fn reader_protocol_error_joins_cleanup_before_returning_to_terminal_publisher() {
        assert_reader_reset_barrier(true).await;
    }

    async fn assert_reader_reset_barrier(protocol_error: bool) {
        use std::{
            future::Future,
            sync::{Arc, atomic::AtomicBool},
            task::Poll,
        };

        let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
        fs::write(tree.child("native/source.bin"), b"reader").unwrap();
        let initial_capacity = transfers.inner.capacity.available().0;
        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("reset-reader"),
                    path: path(&tree, "/source.bin"),
                    byte_range: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .unwrap();
        let TransferRecord::Reader(record) = transfers.record(&opened.reader.0).unwrap() else {
            panic!("expected reader");
        };
        let (file, producer) = {
            let mut reader = record.lock().await;
            (
                reader.file.take().unwrap(),
                transfers.track_producer(reader.producing.clone()),
            )
        };
        // A sibling producer remains blocked: target cleanup must not join the Session.
        let sibling = transfers.track_producer(Arc::new(AtomicBool::new(false)));
        let frame = DataFrame {
            session_id: "session-test".to_owned(),
            kind: DataFrameKind::Reset,
            handle: opened.reader.0,
            offset: 0,
            payload: Vec::new(),
            reset_status: Some(DataResetStatus::Cancelled),
        };
        let mut incoming = frame.clone();
        if protocol_error {
            incoming.kind = DataFrameKind::EndAck;
        }
        let mut reset = Box::pin(transfers.handle_frame(incoming));
        let mut duplicate = Box::pin(transfers.handle_frame(frame));
        std::future::poll_fn(|cx| {
            assert!(reset.as_mut().poll(cx).is_pending());
            assert!(duplicate.as_mut().poll(cx).is_pending());
            Poll::Ready(())
        })
        .await;
        assert!(outbound.try_recv().is_err());
        assert!(matches!(
            transfers.reserve_record(),
            Err(TransferError::Busy)
        ));
        assert_eq!(transfers.inner.capacity.available().0, initial_capacity - 1);
        drop(file);
        drop(producer);
        tokio::time::timeout(Duration::from_secs(2), async {
            let result = reset.await;
            assert_eq!(
                result,
                if protocol_error {
                    Err(TransferError::Protocol)
                } else {
                    Ok(())
                }
            );
            duplicate.await.unwrap();
        })
        .await
        .unwrap();
        if !protocol_error {
            assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Reset);
        }
        assert!(outbound.try_recv().is_err());
        assert_eq!(transfers.inner.active_producers.load(Ordering::Acquire), 1);
        assert_eq!(transfers.inner.capacity.available().0, initial_capacity);
        drop(
            transfers
                .reserve_record()
                .expect("reopen needs no collection sweep"),
        );
        drop(sibling);
        transfers.close_session().await;
    }

    #[tokio::test]
    async fn reader_close_is_the_only_terminal_acceptance_action() {
        let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
        let content = b"reader-content";
        fs::write(tree.child("native/source.bin"), content).expect("writes source");
        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("open-reader"),
                    path: path(&tree, "/source.bin"),
                    byte_range: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens reader");

        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Attach,
                handle: opened.reader.0.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .expect("attaches reader");
        assert_eq!(
            outbound.recv().await.expect("attached frame").kind,
            DataFrameKind::Attached
        );
        let mut received = Vec::new();
        loop {
            let frame = outbound.recv().await.expect("reader frame");
            match frame.kind {
                DataFrameKind::Chunk => {
                    assert_eq!(frame.offset, received.len() as u64);
                    received.extend(frame.payload);
                    transfers
                        .handle_frame(DataFrame {
                            session_id: "session-test".to_owned(),
                            kind: DataFrameKind::Credit,
                            handle: opened.reader.0.clone(),
                            offset: received.len() as u64,
                            payload: Vec::new(),
                            reset_status: None,
                        })
                        .await
                        .expect("credits consumed chunk");
                }
                DataFrameKind::End => {
                    assert_eq!(frame.offset, received.len() as u64);
                    break;
                }
                other => panic!("unexpected reader frame: {other:?}"),
            }
        }
        assert_eq!(received, content);
        let completion = transfers
            .close_reader(&opened.reader)
            .await
            .expect("closes complete reader")
            .completion;
        assert_eq!(completion.produced_bytes, content.len() as u64);
        assert_eq!(
            completion.digest.value,
            format!("{:x}", Sha256::digest(content))
        );
    }

    #[tokio::test]
    async fn reader_window_bounds_production_and_rejects_unsent_credit() {
        let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
        fs::write(tree.child("native/window.bin"), vec![b'x'; 1024 * 1024]).unwrap();
        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("window-reader"),
                    path: path(&tree, "/window.bin"),
                    byte_range: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .unwrap();
        let mut frame = DataFrame {
            session_id: "session-test".to_owned(),
            kind: DataFrameKind::Attach,
            handle: opened.reader.0,
            offset: 0,
            payload: Vec::new(),
            reset_status: None,
        };
        transfers.handle_frame(frame.clone()).await.unwrap();
        assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Attached);
        let mut offset = 0;
        for _ in 0..crate::eip::EIP_TRANSFER_WINDOW_CHUNKS {
            let chunk = outbound.recv().await.unwrap();
            assert_eq!(chunk.kind, DataFrameKind::Chunk);
            assert_eq!(chunk.offset, offset);
            offset += chunk.payload.len() as u64;
        }
        let record = {
            let state = transfers.inner.state.lock().unwrap();
            let TransferRecord::Reader(record) = state.records.get(&frame.handle).unwrap() else {
                panic!("expected reader");
            };
            record.clone()
        };
        let mut cancellation = record.lock().await.cancellation.subscribe();
        {
            let credit = transfers.wait_reader_credit(&record, &mut cancellation, false);
            tokio::pin!(credit);
            std::future::poll_fn(|cx| {
                assert!(std::future::Future::poll(credit.as_mut(), cx).is_pending());
                std::task::Poll::Ready(())
            })
            .await;
        }
        assert!(matches!(
            outbound.try_recv(),
            Err(mpsc::error::TryRecvError::Empty)
        ));
        frame.kind = DataFrameKind::Credit;
        frame.offset = offset;
        transfers.handle_frame(frame.clone()).await.unwrap();
        assert_eq!(outbound.recv().await.unwrap().offset, offset);
        frame.offset = u64::MAX;
        assert_eq!(
            transfers.handle_frame(frame).await,
            Err(TransferError::Protocol)
        );
        tokio::time::timeout(Duration::from_secs(1), transfers.close_session())
            .await
            .unwrap();
        assert_eq!(transfers.inner.active_producers.load(Ordering::Acquire), 0);
    }

    #[tokio::test]
    async fn reader_full_window_reset_releases_capacity_without_collection() {
        let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
        fs::write(tree.child("native/window.bin"), vec![b'x'; 1024 * 1024]).unwrap();
        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("window-reset"),
                    path: path(&tree, "/window.bin"),
                    byte_range: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .unwrap();
        let mut frame = DataFrame {
            session_id: "session-test".to_owned(),
            kind: DataFrameKind::Attach,
            handle: opened.reader.0,
            offset: 0,
            payload: Vec::new(),
            reset_status: None,
        };
        transfers.handle_frame(frame.clone()).await.unwrap();
        assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Attached);
        for _ in 0..crate::eip::EIP_TRANSFER_WINDOW_CHUNKS {
            assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Chunk);
        }
        frame.kind = DataFrameKind::Reset;
        frame.reset_status = Some(DataResetStatus::Cancelled);
        tokio::time::timeout(Duration::from_secs(2), transfers.handle_frame(frame))
            .await
            .unwrap()
            .unwrap();
        assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Reset);
        assert_eq!(transfers.inner.active_producers.load(Ordering::Acquire), 0);
        drop(
            transfers
                .reserve_record()
                .expect("RESET returns reusable active capacity"),
        );
        assert!(outbound.try_recv().is_err());
        transfers.close_session().await;
    }

    #[tokio::test]
    async fn reader_waiting_for_credit_expires_without_collection() {
        let (tree, _config, filesystem, transfers, mut outbound) = setup(50);
        fs::write(tree.child("native/window.bin"), vec![b'x'; 1024 * 1024]).unwrap();
        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("expiring-reader"),
                    path: path(&tree, "/window.bin"),
                    byte_range: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .unwrap();
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Attach,
                handle: opened.reader.0.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .unwrap();
        assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Attached);
        let mut offset = 0;
        for _ in 0..crate::eip::EIP_TRANSFER_WINDOW_CHUNKS {
            let chunk = outbound.recv().await.unwrap();
            assert_eq!(chunk.kind, DataFrameKind::Chunk);
            offset += chunk.payload.len() as u64;
        }
        let reset = tokio::time::timeout(Duration::from_secs(1), outbound.recv())
            .await
            .unwrap()
            .unwrap();
        assert_eq!(reset.kind, DataFrameKind::Reset);
        assert_eq!(reset.reset_status, Some(DataResetStatus::Expired));
        assert_eq!(transfers.inner.active_producers.load(Ordering::Acquire), 0);
        drop(
            transfers
                .reserve_record()
                .expect("producer RESET releases capacity before publication"),
        );
        // A delayed cumulative credit cannot revive the producer or emit another RESET.
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Credit,
                handle: opened.reader.0,
                offset,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .unwrap();
        assert!(outbound.try_recv().is_err());
        transfers.close_session().await;
    }

    #[tokio::test]
    async fn maintenance_expiry_preserves_one_reader_reset_and_next_transfer() {
        for peer_first in [false, true] {
            let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
            fs::write(tree.child("native/window.bin"), vec![b'x'; 1024 * 1024]).unwrap();
            let params = FileReaderOpenParams {
                context: context("maintenance-reader"),
                path: path(&tree, "/window.bin"),
                byte_range: None,
                transfer_timeout_ms: None,
            };
            let opened = transfers.open_reader(&filesystem, &params).await.unwrap();
            let mut frame = DataFrame {
                session_id: "session-test".into(),
                kind: DataFrameKind::Attach,
                handle: opened.reader.0.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            };
            transfers.handle_frame(frame.clone()).await.unwrap();
            assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Attached);
            for _ in 0..crate::eip::EIP_TRANSFER_WINDOW_CHUNKS {
                assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Chunk);
            }
            let super::TransferRecord::Reader(reader) = transfers.record(&opened.reader.0).unwrap()
            else {
                panic!("reader");
            };
            // The producer is asleep on CREDIT. Set the absolute expiry under its lock and let
            // maintenance win before that producer gets another turn; no wall-clock race.
            reader.lock().await.deadline = std::time::Instant::now();
            transfers.expire().await;
            if peer_first {
                frame.kind = DataFrameKind::Reset;
                frame.reset_status = Some(DataResetStatus::Cancelled);
                transfers.handle_frame(frame.clone()).await.unwrap();
            }
            let reset = tokio::time::timeout(Duration::from_secs(1), outbound.recv())
                .await
                .expect("maintenance must not swallow the producer's RESET")
                .unwrap();
            assert_eq!(reset.kind, DataFrameKind::Reset);
            assert_eq!(
                reset.reset_status,
                Some(if peer_first {
                    DataResetStatus::Cancelled
                } else {
                    DataResetStatus::Expired
                })
            );
            assert_eq!(transfers.inner.active_producers.load(Ordering::Acquire), 0);
            frame.kind = DataFrameKind::Reset;
            frame.reset_status = Some(DataResetStatus::Cancelled);
            transfers.handle_frame(frame.clone()).await.unwrap();
            frame.kind = DataFrameKind::Credit;
            frame.reset_status = None;
            transfers.handle_frame(frame).await.unwrap();
            assert!(
                outbound.try_recv().is_err(),
                "one terminal notification per reader"
            );
            let next = transfers.open_reader(&filesystem, &params).await.unwrap();
            assert_ne!(next.reader.0, opened.reader.0);
            transfers.close_session().await;
        }
    }

    #[tokio::test]
    async fn inactive_expired_readers_acknowledge_abandonment_once() {
        for attached in [false, true] {
            for close_first in [false, true] {
                let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
                fs::write(tree.child("native/empty.bin"), []).unwrap();
                let opened = transfers
                    .open_reader(
                        &filesystem,
                        &FileReaderOpenParams {
                            context: context("inactive-reader"),
                            path: path(&tree, "/empty.bin"),
                            byte_range: None,
                            transfer_timeout_ms: None,
                        },
                    )
                    .await
                    .unwrap();
                let mut frame = DataFrame {
                    session_id: "session-test".into(),
                    kind: DataFrameKind::Attach,
                    handle: opened.reader.0.clone(),
                    offset: 0,
                    payload: Vec::new(),
                    reset_status: None,
                };
                if attached {
                    transfers.handle_frame(frame.clone()).await.unwrap();
                    assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Attached);
                    assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::End);
                    transfers.wait_for_producers().await;
                }
                let super::TransferRecord::Reader(reader) =
                    transfers.record(&opened.reader.0).unwrap()
                else {
                    panic!("reader");
                };
                reader.lock().await.deadline = std::time::Instant::now();
                if close_first {
                    assert!(matches!(
                        transfers.close_reader(&opened.reader).await,
                        Err(TransferError::Expired)
                    ));
                } else {
                    transfers.expire().await;
                }
                assert!(
                    outbound.try_recv().is_err(),
                    "no unsolicited RESET before ATTACH or after END"
                );
                assert!(reader.lock().await.file.is_none());
                assert!(
                    reader
                        .lock()
                        .await
                        .capacity
                        .as_ref()
                        .unwrap()
                        .active
                        .is_none()
                );
                frame.kind = DataFrameKind::Reset;
                frame.reset_status = Some(DataResetStatus::Cancelled);
                transfers.handle_frame(frame.clone()).await.unwrap();
                assert_eq!(outbound.recv().await.unwrap().kind, DataFrameKind::Reset);
                // A later expired close must not unclaim that already acknowledged RESET.
                assert!(matches!(
                    transfers.close_reader(&opened.reader).await,
                    Err(TransferError::Expired)
                ));
                transfers.handle_frame(frame).await.unwrap();
                assert!(outbound.try_recv().is_err());
                transfers.close_session().await;
            }
        }
    }

    #[tokio::test]
    async fn session_close_waits_for_detached_reader_producers() {
        let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
        fs::write(tree.child("native/source.bin"), vec![b'x'; 1024 * 1024])
            .expect("writes a source that fills the outbound queue");
        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("open-reader-for-close"),
                    path: path(&tree, "/source.bin"),
                    byte_range: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens reader");
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Attach,
                handle: opened.reader.0,
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .expect("attaches reader");
        tokio::time::timeout(Duration::from_secs(1), async {
            while transfers.inner.active_producers.load(Ordering::Acquire) == 0 {
                tokio::task::yield_now().await;
            }
        })
        .await
        .expect("reader producer starts");

        tokio::time::timeout(Duration::from_secs(1), transfers.close_session())
            .await
            .expect("session close cancels and joins the detached producer");
        assert_eq!(transfers.inner.active_producers.load(Ordering::Acquire), 0);
        while outbound.recv().await.is_some() {}
    }

    #[tokio::test]
    async fn reader_accepts_bounded_ranges_from_files_larger_than_mutation_limit() {
        let (tree, _config, filesystem, transfers, _outbound) = setup(60_000);
        let source = fs::File::create(tree.child("native/large.bin")).expect("large source");
        source
            .set_len(2 * 1024 * 1024)
            .expect("extends source beyond the mutation limit");

        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("open-large-range"),
                    path: path(&tree, "/large.bin"),
                    byte_range: Some(FileByteRange {
                        offset: 1024 * 1024,
                        length: Some(16),
                    }),
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("explicit bounded range uses the transfer ceiling");
        assert!(!opened.reader.0.is_empty());
    }

    #[tokio::test]
    async fn reader_clamps_lookahead_to_bytes_available_at_open() {
        let (tree, _config, filesystem, transfers, _outbound) = setup(60_000);
        fs::write(tree.child("native/source.bin"), b"abc").unwrap();
        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("open-lookahead"),
                    path: path(&tree, "/source.bin"),
                    byte_range: Some(FileByteRange {
                        offset: 1,
                        length: Some(transfers.inner.max_transfer_bytes + 1),
                    }),
                    transfer_timeout_ms: None,
                },
            )
            .await
            .unwrap();
        let super::TransferRecord::Reader(reader) = transfers.record(&opened.reader.0).unwrap()
        else {
            panic!("expected a reader");
        };
        assert_eq!(reader.lock().await.max_bytes, 2);
    }

    #[tokio::test]
    async fn reader_treats_eof_before_requested_length_as_success() {
        let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
        let source = tree.child("native/source.bin");
        fs::write(&source, b"abcdefgh").expect("writes source");
        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("open-short-reader"),
                    path: path(&tree, "/source.bin"),
                    byte_range: Some(FileByteRange {
                        offset: 0,
                        length: Some(8),
                    }),
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens bounded reader");
        fs::write(&source, b"abc").expect("shortens source after open");

        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Attach,
                handle: opened.reader.0.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .expect("attaches reader");
        assert_eq!(
            outbound.recv().await.expect("attached frame").kind,
            DataFrameKind::Attached
        );
        let mut received = Vec::new();
        loop {
            let frame = outbound.recv().await.expect("reader frame");
            match frame.kind {
                DataFrameKind::Chunk => {
                    received.extend(frame.payload);
                    transfers
                        .handle_frame(DataFrame {
                            session_id: "session-test".to_owned(),
                            kind: DataFrameKind::Credit,
                            handle: opened.reader.0.clone(),
                            offset: received.len() as u64,
                            payload: Vec::new(),
                            reset_status: None,
                        })
                        .await
                        .expect("credits consumed chunk");
                }
                DataFrameKind::End => break,
                other => panic!("unexpected reader frame: {other:?}"),
            }
        }
        assert_eq!(received, b"abc");
        let completion = transfers
            .close_reader(&opened.reader)
            .await
            .expect("short read closes successfully")
            .completion;
        assert_eq!(completion.produced_bytes, 3);
        assert_eq!(
            completion.digest.value,
            format!("{:x}", Sha256::digest(b"abc"))
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn writer_commit_is_atomic_and_reset_releases_staging_quota() {
        let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
        let missing_parent = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("missing-parent"),
                    path: path(&tree, "/missing-parent/denied.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await;
        assert_eq!(missing_parent, Err(TransferError::NotFound));

        let opened = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("open-writer"),
                    path: path(&tree, "/target.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens writer after denied open released quota");
        assert_eq!(transfers.active_count(), Some(1));
        assert!(!transfers.work_active());
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Attach,
                handle: opened.writer.0.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .expect("attaches writer");
        assert_eq!(
            outbound.recv().await.expect("attached frame").kind,
            DataFrameKind::Attached
        );
        assert_eq!(transfers.active_count(), Some(1));
        assert!(transfers.work_active());
        let content = b"writer-content";
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Chunk,
                handle: opened.writer.0.clone(),
                offset: 0,
                payload: content.to_vec(),
                reset_status: None,
            })
            .await
            .expect("uploads chunk");
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::End,
                handle: opened.writer.0.clone(),
                offset: content.len() as u64,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .expect("seals writer");
        assert_eq!(transfers.active_count(), Some(1));
        assert!(!transfers.work_active());
        assert_eq!(
            outbound.recv().await.expect("chunk credit").kind,
            DataFrameKind::Credit
        );
        assert_eq!(
            outbound.recv().await.expect("end ack").kind,
            DataFrameKind::EndAck
        );
        let digest = ContentDigest {
            algorithm: "sha256".to_owned(),
            value: format!("{:x}", Sha256::digest(content)),
        };
        let operations = OperationLedger::new(
            "env-test".to_owned(),
            7,
            "session-test".to_owned(),
            16,
            std::time::Duration::from_secs(60),
            std::time::Duration::from_secs(60),
            std::sync::Arc::new(tokio::sync::Semaphore::new(4096)),
        );
        let writer = opened.writer;
        let commit = transfers
            .prepare_commit(&FileWriterCommitParams {
                context: context("commit-writer"),
                writer: writer.clone(),
                transferred_bytes: content.len() as u64,
                transfer_digest: digest.clone(),
            })
            .await
            .expect("prepares commit");
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Reset,
                handle: writer.0.clone(),
                offset: content.len() as u64,
                payload: Vec::new(),
                reset_status: Some(crate::eip::DataResetStatus::Cancelled),
            })
            .await
            .expect("operation-owned writer ignores session reset");
        assert_eq!(
            transfers
                .abort_writer(&writer)
                .await
                .expect("observes commit handoff"),
            FileWriterAbortStatus::CommitInProgress
        );
        let commit_result = commit.execute(operations, "commit-writer".to_owned()).await;
        let commit = commit_result.unwrap_or_else(|error| {
            let native = fs::read_dir(tree.child("native"))
                .expect("lists native root")
                .map(|entry| entry.expect("native entry").file_name())
                .collect::<Vec<_>>();
            panic!("commits writer: {error:?}; native={native:?}")
        });
        assert_eq!(commit.transfer_digest, digest);
        assert_eq!(
            fs::read(tree.child("native/target.bin")).expect("reads target"),
            content
        );

        let reset = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("reset-writer"),
                    path: path(&tree, "/reset.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens writer after commit released quota");
        let protocol_error = transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Chunk,
                handle: reset.writer.0.clone(),
                offset: 0,
                payload: b"invalid-before-attach".to_vec(),
                reset_status: None,
            })
            .await;
        assert_eq!(protocol_error, Err(TransferError::Protocol));
        for kind in [
            DataFrameKind::Chunk,
            DataFrameKind::End,
            DataFrameKind::Reset,
        ] {
            transfers
                .handle_frame(DataFrame {
                    session_id: "session-test".to_owned(),
                    kind,
                    handle: reset.writer.0.clone(),
                    offset: 0,
                    payload: Vec::new(),
                    reset_status: (kind == DataFrameKind::Reset)
                        .then_some(crate::eip::DataResetStatus::Cancelled),
                })
                .await
                .expect("late upload frames cannot produce another reset");
        }
        assert!(
            outbound.try_recv().is_err(),
            "aborted transfer emitted another frame"
        );
        assert_eq!(
            transfers
                .abort_writer(&reset.writer)
                .await
                .expect("observes reset writer"),
            FileWriterAbortStatus::AlreadyAborted
        );
        let after_reset = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("after-reset"),
                    path: path(&tree, "/after-reset.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens writer after reset released quota");
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Reset,
                handle: after_reset.writer.0.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: Some(crate::eip::DataResetStatus::Cancelled),
            })
            .await
            .expect("accepts client reset");
        let reset_ack = outbound.recv().await.expect("reset acknowledgement");
        assert_eq!(reset_ack.kind, DataFrameKind::Reset);
        assert_eq!(reset_ack.handle, after_reset.writer.0);
        assert_eq!(
            transfers
                .abort_writer(&after_reset.writer)
                .await
                .expect("observes reset writer"),
            FileWriterAbortStatus::AlreadyAborted
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn session_close_retains_commit_record_until_native_owner_finishes() {
        let (tree, _config, filesystem, transfers, _outbound) = setup(60_000);
        let opened = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("close-during-commit-open"),
                    path: path(&tree, "/close-during-commit.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens writer");
        let digest = ContentDigest {
            algorithm: "sha256".to_owned(),
            value: format!("{:x}", Sha256::digest(b"")),
        };
        let record = match transfers
            .record(&opened.writer.0)
            .expect("writer record exists")
        {
            TransferRecord::Writer(record) => record,
            TransferRecord::Reader(_) => panic!("writer record expected"),
        };
        {
            let mut writer = record.lock().await;
            writer.phase = WriterPhase::Sealed;
            writer.digest = Some(digest.clone());
        }
        let commit = transfers
            .prepare_commit(&FileWriterCommitParams {
                context: context("close-during-commit"),
                writer: opened.writer.clone(),
                transferred_bytes: 0,
                transfer_digest: digest,
            })
            .await
            .expect("hands candidate to commit owner");
        transfers.close_session().await;
        assert!(
            transfers
                .inner
                .state
                .lock()
                .unwrap()
                .records
                .contains_key(&opened.writer.0)
        );
        assert!(record.lock().await.phase == WriterPhase::Committing);
        assert_eq!(
            transfers.abort_writer(&opened.writer).await,
            Err(TransferError::InvalidHandle),
            "a new session cannot address the old session's writer handle"
        );

        let operations = OperationLedger::new(
            "env-test".to_owned(),
            7,
            "session-test".to_owned(),
            16,
            std::time::Duration::from_secs(60),
            std::time::Duration::from_secs(60),
            std::sync::Arc::new(tokio::sync::Semaphore::new(4096)),
        );
        commit
            .execute(operations, "close-during-commit".to_owned())
            .await
            .expect("native commit finishes after session close");
        assert!(transfers.close_session().await);
        assert!(transfers.inner.state.lock().unwrap().records.is_empty());
        assert_eq!(
            fs::read(tree.child("native/close-during-commit.bin")).expect("reads committed file"),
            b""
        );
        assert_eq!(
            transfers
                .open_writer(
                    &filesystem,
                    &FileWriterOpenParams {
                        context: context("late-open"),
                        path: path(&tree, "/late-open.bin"),
                        mode: FileWriteMode::Create,
                        executable: None,
                        transfer_timeout_ms: None,
                    },
                )
                .await,
            Err(TransferError::SessionClosed)
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn session_close_wins_candidate_handoff_when_it_locks_the_writer_first() {
        let (tree, _config, filesystem, transfers, _outbound) = setup(60_000);
        let opened = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("close-wins-open"),
                    path: path(&tree, "/close-wins.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens writer");
        let digest = ContentDigest {
            algorithm: "sha256".to_owned(),
            value: format!("{:x}", Sha256::digest(b"")),
        };
        let record = match transfers
            .record(&opened.writer.0)
            .expect("writer record exists")
        {
            TransferRecord::Writer(record) => record,
            TransferRecord::Reader(_) => panic!("writer record expected"),
        };
        let mut held = record.lock().await;
        held.phase = WriterPhase::Sealed;
        held.digest = Some(digest.clone());

        let close_registry = transfers.clone();
        let closing = tokio::spawn(async move {
            close_registry.close_session().await;
        });
        tokio::task::yield_now().await;
        assert!(!closing.is_finished());

        let prepare_registry = transfers.clone();
        let writer = opened.writer.clone();
        let preparing = tokio::spawn(async move {
            prepare_registry
                .prepare_commit(&FileWriterCommitParams {
                    context: context("close-wins-commit"),
                    writer,
                    transferred_bytes: 0,
                    transfer_digest: digest,
                })
                .await
        });
        tokio::task::yield_now().await;
        drop(held);

        closing.await.expect("session close finishes");
        assert!(matches!(
            preparing.await.expect("prepare task finishes"),
            Err(TransferError::WrongState)
        ));
        assert!(transfers.inner.state.lock().unwrap().records.is_empty());
        assert!(!tree.child("native/close-wins.bin").exists());
        assert_eq!(
            fs::read_dir(tree.child("native"))
                .expect("native directory")
                .filter_map(Result::ok)
                .filter(|entry| entry
                    .file_name()
                    .to_string_lossy()
                    .starts_with(".eip-stage-"))
                .count(),
            0
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn append_commit_rehashes_the_staged_prefix() {
        let (tree, _config, filesystem, transfers, mut outbound) = setup(60_000);
        let target = tree.child("native/append.bin");
        fs::write(&target, b"prefix").expect("writes append target");
        let opened = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("append-open"),
                    path: path(&tree, "/append.bin"),
                    mode: FileWriteMode::Append,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens append writer");
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Attach,
                handle: opened.writer.0.clone(),
                offset: 0,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .expect("attaches append writer");
        assert_eq!(
            outbound.recv().await.expect("attached frame").kind,
            DataFrameKind::Attached
        );
        let suffix = b"-suffix";
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::Chunk,
                handle: opened.writer.0.clone(),
                offset: 0,
                payload: suffix.to_vec(),
                reset_status: None,
            })
            .await
            .expect("uploads append suffix");
        transfers
            .handle_frame(DataFrame {
                session_id: "session-test".to_owned(),
                kind: DataFrameKind::End,
                handle: opened.writer.0.clone(),
                offset: suffix.len() as u64,
                payload: Vec::new(),
                reset_status: None,
            })
            .await
            .expect("seals append writer");
        assert_eq!(
            outbound.recv().await.expect("chunk credit").kind,
            DataFrameKind::Credit
        );
        assert_eq!(
            outbound.recv().await.expect("end ack").kind,
            DataFrameKind::EndAck
        );

        let record = match transfers
            .record(&opened.writer.0)
            .expect("append writer record")
        {
            TransferRecord::Writer(record) => record,
            TransferRecord::Reader(_) => panic!("writer record expected"),
        };
        let mut candidate = {
            let writer = record.lock().await;
            writer
                .candidate
                .as_ref()
                .expect("staged candidate")
                .file
                .try_clone()
                .expect("clones staged candidate")
        };
        candidate
            .seek(std::io::SeekFrom::Start(0))
            .expect("seeks staged prefix");
        candidate.write_all(b"X").expect("corrupts staged prefix");
        candidate.sync_all().expect("syncs corruption");

        let digest = ContentDigest {
            algorithm: "sha256".to_owned(),
            value: format!("{:x}", Sha256::digest(suffix)),
        };
        let operations = OperationLedger::new(
            "env-test".to_owned(),
            7,
            "session-test".to_owned(),
            16,
            std::time::Duration::from_secs(60),
            std::time::Duration::from_secs(60),
            std::sync::Arc::new(tokio::sync::Semaphore::new(4096)),
        );
        let result = transfers
            .prepare_commit(&FileWriterCommitParams {
                context: context("append-commit"),
                writer: opened.writer,
                transferred_bytes: suffix.len() as u64,
                transfer_digest: digest,
            })
            .await
            .expect("hands off append commit")
            .execute(operations, "append-commit".to_owned())
            .await;
        assert!(matches!(result, Err(TransferError::IntegrityMismatch)));
        assert_eq!(fs::read(target).expect("reads unchanged target"), b"prefix");
    }

    #[tokio::test]
    async fn terminal_history_access_refreshes_retention_and_observers_delay_collection() {
        let (tree, _config, filesystem, transfers, _outbound) = setup(60_000);
        let opened = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("terminal-history"),
                    path: path(&tree, "/history.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .unwrap();
        transfers.abort_writer(&opened.writer).await.unwrap();
        // A future sentinel proves access replaces the recorded timestamp without
        // subtracting a full retention period from a freshly booted Windows clock.
        let sentinel = std::time::Instant::now() + transfers.inner.terminal_ttl;
        *transfers
            .inner
            .state
            .lock()
            .unwrap()
            .terminal_access
            .get_mut(&opened.writer.0)
            .unwrap() = sentinel;
        let observer = transfers.record(&opened.writer.0).unwrap();
        assert!(transfers.inner.state.lock().unwrap().terminal_access[&opened.writer.0] < sentinel);
        transfers.collect();
        assert!(
            transfers
                .inner
                .state
                .lock()
                .unwrap()
                .records
                .contains_key(&opened.writer.0)
        );
        let collect_expired = || {
            transfers.inner.state.lock().unwrap().prune(
                std::time::Instant::now() + transfers.inner.terminal_ttl,
                transfers.inner.terminal_ttl,
            );
        };
        collect_expired();
        assert!(
            transfers
                .inner
                .state
                .lock()
                .unwrap()
                .records
                .contains_key(&opened.writer.0)
        );
        drop(observer);
        collect_expired();
        assert!(matches!(
            transfers.record(&opened.writer.0),
            Err(TransferError::InvalidHandle)
        ));
    }

    #[tokio::test]
    async fn expired_reader_complete_close_becomes_terminal() {
        let (tree, _config, filesystem, transfers, _outbound) = setup(1);
        fs::write(tree.child("native/expired.bin"), b"expired").expect("writes reader source");
        let opened = transfers
            .open_reader(
                &filesystem,
                &FileReaderOpenParams {
                    context: context("expiring-reader"),
                    path: path(&tree, "/expired.bin"),
                    byte_range: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens reader");
        tokio::time::sleep(std::time::Duration::from_millis(5)).await;
        assert_eq!(
            transfers.close_reader(&opened.reader).await,
            Err(TransferError::Expired)
        );
        assert_eq!(
            transfers.close_reader(&opened.reader).await,
            Err(TransferError::Expired)
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn abort_reports_candidate_cleanup_failure() {
        let (tree, _config, filesystem, transfers, _outbound) = setup(60_000);
        let opened = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("cleanup-failure-open"),
                    path: path(&tree, "/cleanup-failure.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("opens writer");
        let record = match transfers
            .record(&opened.writer.0)
            .expect("writer record exists")
        {
            TransferRecord::Writer(record) => record,
            TransferRecord::Reader(_) => panic!("writer record expected"),
        };
        let candidate_name = record
            .lock()
            .await
            .candidate
            .as_ref()
            .expect("candidate exists")
            .name
            .clone();
        let candidate_path = tree.child("native").join(&candidate_name);
        fs::remove_file(&candidate_path).expect("external actor removes candidate name");
        fs::create_dir(&candidate_path).expect("external actor replaces candidate with directory");

        assert_eq!(
            transfers.abort_writer(&opened.writer).await,
            Err(TransferError::CleanupFailed)
        );
        fs::remove_dir(candidate_path).expect("remove replacement directory");
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[tokio::test]
    async fn expired_writer_cleanup_returns_candidate_capacity() {
        let (tree, _config, filesystem, transfers, _outbound) = setup(1);
        let first = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("expiring-writer"),
                    path: path(&tree, "/first.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("first writer opens");
        tokio::time::sleep(std::time::Duration::from_millis(5)).await;
        transfers.expire().await;
        let second = transfers
            .open_writer(
                &filesystem,
                &FileWriterOpenParams {
                    context: context("replacement-writer"),
                    path: path(&tree, "/second.bin"),
                    mode: FileWriteMode::Create,
                    executable: None,
                    transfer_timeout_ms: None,
                },
            )
            .await
            .expect("expired writer released the single candidate slot");
        assert_eq!(candidate_count(&tree), 1);
        assert_eq!(
            transfers
                .abort_writer(&first.writer)
                .await
                .expect("expired writer remains terminal"),
            FileWriterAbortStatus::AlreadyAborted
        );
        assert_eq!(
            transfers
                .abort_writer(&second.writer)
                .await
                .expect("second writer aborts"),
            FileWriterAbortStatus::Aborted
        );
        assert_eq!(candidate_count(&tree), 0);
    }
}

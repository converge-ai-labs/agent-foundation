use std::{
    collections::{BTreeMap, VecDeque},
    io::{BufRead, BufReader, Read, Seek, SeekFrom, Write},
    path::{Path, PathBuf},
    sync::Arc,
};

use globset::GlobBuilder;
use ignore::gitignore::{Gitignore, GitignoreBuilder};
use regex::Regex;
use serde::Serialize;
use sha2::{Digest, Sha256};

use crate::{
    eip::{
        ContentDigest, EIPPath, FileCopyParams, FileDiscoverDocumentsParams,
        FileDiscoverDocumentsResult, FileDiscoveryPosition, FileDocument, FileDocumentFailure,
        FileDocumentFailurePhase, FileDocumentText, FileFindParams, FileFindResult, FileInfo,
        FileKind, FileListEntry, FileListParams, FileListResult, FileMkdirParams, FileMoveParams,
        FilePatchTextParams, FileReadTextParams, FileReadTextResult, FileRemoveParams,
        FileSearchMatch, FileSearchParams, FileSearchResult, FileStatParams, FileStatResult,
        FileTreeParams, FileTreeResult, FileWriteMode, FileWriteTextParams, SearchMode,
    },
    filesystem::{DeviceFilesystem, PathError, StagedCandidate},
    operation::{OperationInterruption, OperationLedger},
    transfer::file_info,
};

fn discovery_failure(
    path: &EIPPath,
    phase: FileDocumentFailurePhase,
    error: ResourceError,
) -> FileDocument {
    FileDocument::Failure(FileDocumentFailure {
        kind: "failure".to_owned(),
        path: path.clone(),
        phase,
        error: crate::daemon::map_resource_error(error),
    })
}

fn discovery_result_within_limit(
    result: FileDiscoverDocumentsResult,
    limit: u64,
) -> Result<FileDiscoverDocumentsResult, ResourceError> {
    if serde_json::to_vec(&result)
        .map_err(|_| ResourceError::Internal)?
        .len() as u64
        > limit
    {
        return Err(ResourceError::OutputLimit);
    }
    Ok(result)
}

fn json_text_prefix_end(text: &str, max_bytes: u64) -> usize {
    let mut used = 0;
    let mut end = 0;
    for (offset, character) in text.char_indices() {
        let bytes = match character {
            '"' | '\\' | '\n' | '\r' | '\t' | '\u{0008}' | '\u{000c}' => 2,
            '\u{0000}'..='\u{001f}' => 6,
            _ => character.len_utf8() as u64,
        };
        if used + bytes > max_bytes {
            break;
        }
        used += bytes;
        end = offset + character.len_utf8();
    }
    end
}

const MAX_TRAVERSAL_ENTRIES: usize = 10_000;
const MAX_TRAVERSAL_DEPTH: u32 = 128;
const MAX_PATTERN_BYTES: usize = 16 * 1024;
const MAX_PATCH_LINE_BYTES: usize = 64 * 1024;
const MAX_PATCH_HUNKS: u64 = 10_000;
const MAX_SEARCH_BYTES_PER_FILE: u64 = 64 * 1024 * 1024;
const MAX_SEARCH_BYTES_PER_OPERATION: u64 = 256 * 1024 * 1024;

type IgnoreStack = Arc<Vec<Arc<IgnoreSpec>>>;
type TraversalEntry = (PathBuf, String, u32, IgnoreStack, bool);
// Covers the maximally escaped 128-byte request ID (768 bytes), compact
// daemon-issued Session selector, JSON-RPC envelope, and page result metadata.
const RESPONSE_RESERVE_BYTES: u64 = 1024;
const MAX_GIT_IGNORE_BYTES: u64 = 1024 * 1024;

struct IgnoreSpec {
    base: PathBuf,
    matcher: Gitignore,
}

#[derive(Clone)]
pub(crate) struct ResourceRegistry {
    inner: Arc<ResourceInner>,
    page_response_bytes: u64,
}

struct ResourceInner {
    max_inline_bytes: u64,
    max_response_bytes: u64,
    operations: OperationLedger,
}

#[derive(Clone)]
struct RemovePlanEntry {
    relative: PathBuf,
    directory: bool,
}

#[derive(Clone, Copy)]
struct WalkOptions {
    max_depth: u32,
    include_hidden: bool,
    respect_git_ignore: bool,
}

struct PageCollector<T> {
    offset: u64,
    max_results: usize,
    max_bytes: u64,
    keep: usize,
    matched: u64,
    items: BTreeMap<Vec<u8>, T>,
}

#[derive(Debug, PartialEq, Eq)]
pub(crate) enum ResourceError {
    Invalid,
    InvalidInput {
        field: &'static str,
        reason: &'static str,
    },
    Denied,
    NotFound,
    Conflict,
    Unsupported,
    Limit,
    OutputLimit,
    Cancelled,
    Timeout,
    UnknownOutcome,
    Io,
    Internal,
    PartialRemove {
        removed_entries: u64,
        cause: Box<ResourceError>,
    },
}

impl ResourceRegistry {
    pub(crate) fn new(config: &crate::config::Config, operations: OperationLedger) -> Self {
        Self {
            inner: Arc::new(ResourceInner {
                max_inline_bytes: config.limits.max_output_preview_bytes,
                max_response_bytes: config.limits.max_response_bytes,
                operations,
            }),
            page_response_bytes: config.limits.max_response_bytes,
        }
    }

    pub(crate) fn with_page_response_budget(&self, budget: Option<u64>) -> Self {
        Self {
            inner: Arc::clone(&self.inner),
            page_response_bytes: self.page_response_bytes.min(budget.unwrap_or(u64::MAX)),
        }
    }

    pub(crate) fn stat(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileStatParams,
    ) -> Result<FileStatResult, ResourceError> {
        self.check_cancelled(&params.context.operation_id)?;
        let filesystem = Arc::clone(filesystem);
        let metadata = filesystem
            .metadata(&params.path, params.follow_symlinks)
            .map_err(map_path_error)?;
        Ok(FileStatResult {
            info: file_info(&params.path, &metadata),
        })
    }

    pub(crate) fn read_text(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileReadTextParams,
    ) -> Result<FileReadTextResult, ResourceError> {
        self.check_cancelled(&params.context.operation_id)?;
        let filesystem = Arc::clone(filesystem);
        let opened = filesystem
            .open_regular(&params.path)
            .map_err(map_path_error)?;
        let info = file_info(&params.path, &opened.metadata);
        let max_bytes = self
            .inner
            .max_inline_bytes
            .min(
                self.inner
                    .max_response_bytes
                    .saturating_sub(RESPONSE_RESERVE_BYTES),
            )
            .max(1);
        let max_bytes = match params.text_byte_limit {
            Some(0) => return Err(ResourceError::Limit),
            Some(limit) => max_bytes.min(limit),
            None => max_bytes,
        };
        let selection = read_text_selection(
            opened.file,
            params.line_offset,
            params.line_limit,
            params.max_line_length,
            max_bytes,
            &self.inner.operations,
            &params.context.operation_id,
        )?;
        Ok(FileReadTextResult {
            info,
            text: selection.text,
            line_offset: params.line_offset,
            lines_read: selection.lines_read,
            has_more: selection.has_more,
            truncated_lines: selection.truncated_lines,
        })
    }

    pub(crate) fn discover_documents(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileDiscoverDocumentsParams,
    ) -> Result<FileDiscoverDocumentsResult, ResourceError> {
        let basename = &params.basename;
        if basename.is_empty()
            || matches!(basename.as_str(), "." | "..")
            || basename.contains(['/', '\\', '\0'])
        {
            return Err(ResourceError::InvalidInput {
                field: "basename",
                reason: "expected one literal filename",
            });
        }
        if params.max_entries == 0
            || params.max_entries as usize > MAX_TRAVERSAL_ENTRIES
            || params.line_limit == 0
            || params.max_line_length == 0
            || params.text_byte_limit == Some(0)
            || params.result_byte_limit == 0
        {
            return Err(ResourceError::Limit);
        }
        self.check_cancelled(&params.context.operation_id)?;
        let root = filesystem
            .resolve_followed(&params.root)
            .map_err(map_path_error)?;
        let reader =
            std::fs::read_dir(root).map_err(|error| map_path_error(PathError::from_io(error)))?;
        let mut result = FileDiscoverDocumentsResult {
            documents: Vec::new(),
            next_position: None,
            entries_exceeded: false,
            omitted_unrepresentable_entries: 0,
        };
        let mut children = Vec::new();
        let mut entries = 0;
        for entry in reader {
            self.check_cancelled(&params.context.operation_id)?;
            let entry = entry.map_err(|error| map_path_error(PathError::from_io(error)))?;
            let Ok(name) = entry.file_name().into_string() else {
                result.omitted_unrepresentable_entries += 1;
                continue;
            };
            if name.contains(['/', '\0']) {
                result.omitted_unrepresentable_entries += 1;
                continue;
            }
            if name.starts_with('.') {
                continue;
            }
            entries += 1;
            if entries > params.max_entries {
                result.entries_exceeded = true;
                return discovery_result_within_limit(result, self.discovery_byte_limit(params));
            }
            if entry.file_type().map_err(|_| ResourceError::Io)?.is_dir() {
                children.push(join_logical(&params.root.path, &name));
            }
        }
        children.sort_by(|left, right| left.as_bytes().cmp(right.as_bytes()));
        let candidates = std::iter::once(params.root.path.clone())
            .chain(children)
            .collect::<Vec<_>>();
        let position = params.position.clone().unwrap_or(FileDiscoveryPosition {
            candidate_offset: 0,
            text_byte_offset: 0,
        });
        if position.candidate_offset > candidates.len() as u64 {
            return Err(ResourceError::Conflict);
        }
        let limit = self.discovery_byte_limit(params);
        // Reserve a maximal continuation and the documents array before collecting items.
        result.next_position = Some(FileDiscoveryPosition {
            candidate_offset: u64::MAX,
            text_byte_offset: u64::MAX,
        });
        let mut used = serde_json::to_vec(&result)
            .map_err(|_| ResourceError::Internal)?
            .len() as u64
            + 16;
        result.next_position = None;
        for (index, directory) in candidates
            .iter()
            .enumerate()
            .skip(position.candidate_offset as usize)
        {
            self.check_cancelled(&params.context.operation_id)?;
            let path = EIPPath {
                path: join_logical(directory, basename),
            };
            let offset = if index as u64 == position.candidate_offset {
                position.text_byte_offset
            } else {
                0
            };
            let document = self.discover_document(filesystem, params, &path)?;
            let Some(mut document) = document else {
                if offset != 0 {
                    return Err(ResourceError::Conflict);
                }
                continue;
            };
            if let FileDocument::Text(text) = &mut document {
                let offset = usize::try_from(offset).map_err(|_| ResourceError::Conflict)?;
                if offset > text.prefix.text.len() || !text.prefix.text.is_char_boundary(offset) {
                    return Err(ResourceError::Conflict);
                }
                text.text_byte_offset = offset as u64;
                text.prefix.text = text.prefix.text[offset..].to_owned();
            } else if offset != 0 {
                return Err(ResourceError::Conflict);
            }
            let size = serde_json::to_vec(&document)
                .map_err(|_| ResourceError::Internal)?
                .len() as u64
                + 1;
            if used.saturating_add(size) > limit {
                if !result.documents.is_empty() {
                    result.next_position = Some(FileDiscoveryPosition {
                        candidate_offset: index as u64,
                        text_byte_offset: offset,
                    });
                    return discovery_result_within_limit(result, limit);
                }
                let FileDocument::Text(text) = &mut document else {
                    return Err(ResourceError::OutputLimit);
                };
                let full_text = std::mem::take(&mut text.prefix.text);
                let overhead = serde_json::to_vec(&document)
                    .map_err(|_| ResourceError::Internal)?
                    .len() as u64
                    + 1;
                let end = json_text_prefix_end(
                    &full_text,
                    limit.saturating_sub(used).saturating_sub(overhead),
                );
                if end == 0 {
                    return Err(ResourceError::OutputLimit);
                }
                let FileDocument::Text(text) = &mut document else {
                    unreachable!()
                };
                text.prefix.text = full_text[..end].to_owned();
                result.next_position = Some(FileDiscoveryPosition {
                    candidate_offset: index as u64,
                    text_byte_offset: offset + end as u64,
                });
                result.documents.push(document);
                return discovery_result_within_limit(result, limit);
            }
            used += size;
            result.documents.push(document);
        }
        if position.candidate_offset == candidates.len() as u64 && position.text_byte_offset != 0 {
            return Err(ResourceError::Conflict);
        }
        discovery_result_within_limit(result, limit)
    }

    fn discovery_byte_limit(&self, params: &FileDiscoverDocumentsParams) -> u64 {
        params.result_byte_limit.min(
            self.page_response_bytes
                .saturating_sub(RESPONSE_RESERVE_BYTES),
        )
    }

    fn discover_document(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileDiscoverDocumentsParams,
        path: &EIPPath,
    ) -> Result<Option<FileDocument>, ResourceError> {
        let opened = match filesystem.open_regular(path) {
            Ok(opened) => opened,
            Err(PathError::NotFound | PathError::NotRegular | PathError::Unsupported) => {
                return Ok(None);
            }
            Err(error) => {
                return Ok(Some(discovery_failure(
                    path,
                    FileDocumentFailurePhase::Probe,
                    map_path_error(error),
                )));
            }
        };
        let max_bytes = self
            .inner
            .max_inline_bytes
            .min(
                self.inner
                    .max_response_bytes
                    .saturating_sub(RESPONSE_RESERVE_BYTES),
            )
            .max(1)
            .min(params.text_byte_limit.unwrap_or(u64::MAX));
        let selection = match read_text_selection(
            opened.file,
            0,
            params.line_limit,
            params.max_line_length,
            max_bytes,
            &self.inner.operations,
            &params.context.operation_id,
        ) {
            Ok(selection) => selection,
            Err(error @ (ResourceError::Cancelled | ResourceError::Timeout)) => return Err(error),
            Err(error) => {
                return Ok(Some(discovery_failure(
                    path,
                    FileDocumentFailurePhase::Read,
                    error,
                )));
            }
        };
        let prefix_byte_length = selection.text.len() as u64;
        let prefix_digest = ContentDigest {
            algorithm: "sha256".to_owned(),
            value: format!("{:x}", Sha256::digest(selection.text.as_bytes())),
        };
        Ok(Some(FileDocument::Text(FileDocumentText {
            kind: "text".to_owned(),
            prefix: FileReadTextResult {
                info: file_info(path, &opened.metadata),
                text: selection.text,
                line_offset: 0,
                lines_read: selection.lines_read,
                has_more: selection.has_more,
                truncated_lines: selection.truncated_lines,
            },
            text_byte_offset: 0,
            prefix_byte_length,
            prefix_digest,
        })))
    }

    pub(crate) fn list(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileListParams,
    ) -> Result<FileListResult, ResourceError> {
        if params.max_results == 0 {
            return Err(ResourceError::Limit);
        }
        let filesystem = Arc::clone(filesystem);
        let metadata = filesystem
            .metadata(&params.path, true)
            .map_err(map_path_error)?;
        if !metadata.is_dir() {
            return Err(ResourceError::Denied);
        }
        let mut page = PageCollector::new(
            params.offset,
            params.max_results,
            self.response_item_limit(),
        );
        let omitted = walk_entries(
            &filesystem,
            &params.path,
            WalkOptions {
                max_depth: 1,
                include_hidden: params.include_hidden,
                respect_git_ignore: false,
            },
            &self.inner.operations,
            &params.context.operation_id,
            |entry| {
                if params.include_hidden || !is_hidden_path(&entry.relative_path) {
                    let key = entry.relative_path.as_bytes().to_vec();
                    page.push(key, entry)?;
                }
                Ok(true)
            },
        )?;
        let (entries, has_more) = page.finish()?;
        Ok(FileListResult {
            entries,
            offset: params.offset,
            has_more,
            omitted_unrepresentable_entries: omitted,
        })
    }

    pub(crate) fn tree(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileTreeParams,
    ) -> Result<FileTreeResult, ResourceError> {
        if params.max_depth == 0
            || params.max_depth > 16
            || params.max_entries == 0
            || params.max_entries > 4096
            || params.max_directory_calls == 0
            || params.max_directory_calls > 1024
            || params.metadata_byte_limit == 0
            || params.metadata_byte_limit > 256 * 1024
            || params.result_byte_limit == 0
        {
            return Err(ResourceError::Limit);
        }
        let mut result = FileTreeResult {
            entries: Vec::new(),
            truncated: false,
            directory_calls: 0,
        };
        let mut pending = VecDeque::from([(params.root.clone(), 0_u32, 0_u64)]);
        let mut used = 0_u64;
        let limit = params.result_byte_limit.min(self.response_item_limit());
        let mut wire_used = serde_json::to_vec(&result)
            .map_err(|_| ResourceError::Internal)?
            .len() as u64;
        if wire_used > limit {
            return Err(ResourceError::OutputLimit);
        }
        while let Some((path, depth, offset)) = pending.pop_front() {
            self.check_cancelled(&params.context.operation_id)?;
            if result.directory_calls >= params.max_directory_calls
                || result.entries.len() >= params.max_entries as usize
                || used >= params.metadata_byte_limit
            {
                result.truncated = true;
                break;
            }
            let page = self.list(
                filesystem,
                &FileListParams {
                    context: params.context.clone(),
                    path: path.clone(),
                    offset,
                    max_results: params.max_entries - result.entries.len() as u32,
                    include_hidden: params.include_hidden,
                },
            )?;
            result.directory_calls += 1;
            result.truncated |= page.omitted_unrepresentable_entries > 0;
            let page_count = page.entries.len();
            for mut entry in page.entries {
                let suffix = entry
                    .info
                    .path
                    .path
                    .strip_prefix(params.root.path.trim_end_matches('/'))
                    .ok_or(ResourceError::Internal)?;
                let mut value = serde_json::json!({"kind": entry.info.kind, "path": suffix});
                if let Some(size) = entry.info.size_bytes {
                    value["size"] = serde_json::json!(size);
                }
                let cost = (serde_json::to_vec(&value)
                    .map_err(|_| ResourceError::Internal)?
                    .len() as u64)
                    .saturating_add(params.path_prefix_bytes)
                    .saturating_add(1);
                entry.relative_path = suffix.trim_start_matches('/').to_owned();
                let wire_cost = serde_json::to_vec(&entry)
                    .map_err(|_| ResourceError::Internal)?
                    .len() as u64
                    + 1;
                // Reserve counter digit growth and envelope state independently from metadata accounting.
                if used.saturating_add(cost) > params.metadata_byte_limit
                    || wire_used.saturating_add(wire_cost).saturating_add(16) > limit
                {
                    result.truncated = true;
                    return Ok(result);
                }
                used += cost;
                wire_used += wire_cost;
                if entry.info.kind == FileKind::Directory {
                    if depth + 1 < params.max_depth {
                        pending.push_back((entry.info.path.clone(), depth + 1, 0));
                    } else {
                        result.truncated = true;
                    }
                }
                result.entries.push(entry);
            }
            if page.has_more {
                if page_count == 0 {
                    result.truncated = true;
                    break;
                }
                pending.push_front((path, depth, offset + page_count as u64));
            }
        }
        Ok(result)
    }

    pub(crate) fn find(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileFindParams,
    ) -> Result<FileFindResult, ResourceError> {
        if params.max_results == 0 {
            return Err(ResourceError::Limit);
        }
        let matcher = PathMatcher::new(&params.pattern, "pattern")?;
        let filesystem = Arc::clone(filesystem);
        let mut page = PageCollector::new(
            params.offset,
            params.max_results,
            self.response_item_limit(),
        );
        let omitted = walk_entries(
            &filesystem,
            &params.root,
            WalkOptions {
                max_depth: if params.recursive {
                    MAX_TRAVERSAL_DEPTH
                } else {
                    1
                },
                include_hidden: params.include_hidden,
                respect_git_ignore: params.respect_git_ignore,
            },
            &self.inner.operations,
            &params.context.operation_id,
            |entry| {
                if (params.include_hidden || !is_hidden_path(&entry.relative_path))
                    && matcher.matches(&entry.relative_path)
                    && (params.kinds.is_empty() || params.kinds.contains(&entry.info.kind))
                {
                    let key = entry.relative_path.as_bytes().to_vec();
                    page.push(key, entry)?;
                }
                Ok(true)
            },
        )?;
        let (entries, has_more) = page.finish()?;
        Ok(FileFindResult {
            entries,
            offset: params.offset,
            has_more,
            omitted_unrepresentable_entries: omitted,
        })
    }

    pub(crate) fn search(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileSearchParams,
    ) -> Result<FileSearchResult, ResourceError> {
        if params.max_results == 0
            || params.max_line_length == 0
            || params.max_file_bytes == 0
            || params.context_lines > 20
            || params.max_matches_per_file == Some(0)
            || params.max_files == Some(0)
        {
            return Err(ResourceError::Invalid);
        }
        let content = ContentMatcher::new(params.mode, &params.query, params.case_sensitive)?;
        let include = PathMatcher::new(&params.include_pattern, "include_pattern")?;
        let filesystem = Arc::clone(filesystem);
        // Inspect shape without opening the final component. Canonicalizing a FIFO
        // can open/block on some platforms; special files are never search input.
        let relative = filesystem
            .resolve_entry(&params.root)
            .map_err(map_path_error)?;
        let shape = std::fs::metadata(&relative)
            .map_err(|error| map_path_error(PathError::from_io(error)))?;
        if !shape.is_file() && !shape.is_dir() {
            return Err(ResourceError::InvalidInput {
                field: "root",
                reason: "not_searchable",
            });
        }
        let metadata = filesystem
            .metadata(&params.root, true)
            .map_err(map_path_error)?;
        let single_file = metadata.is_file();
        let mut page = SearchPage {
            matches: Vec::new(),
            matched: 0,
            encoded_bytes: 0,
            byte_limited: false,
            offset: params.offset,
            max_results: u64::from(params.max_results),
            max_bytes: self.response_item_limit(),
        };
        let mut scanned_bytes = 0_u64;
        let mut scanned_files = 0_u32;
        let max_file_bytes = params.max_file_bytes.min(MAX_SEARCH_BYTES_PER_FILE);
        let mut search_entry = |entry: FileListEntry| {
            if entry.info.kind != FileKind::File
                || (!single_file && !params.include_hidden && is_hidden_path(&entry.relative_path))
                || !include.matches(&entry.relative_path)
                || entry
                    .info
                    .size_bytes
                    .is_some_and(|size| size > max_file_bytes)
            {
                return Ok(true);
            }
            self.check_cancelled(&params.context.operation_id)?;
            scanned_files += 1;
            // Keep the previous files' page intact if this file has invalid text
            // even after its final retained match.
            let checkpoint = (
                page.matches.len(),
                page.matched,
                page.encoded_bytes,
                page.byte_limited,
            );
            match search_file(
                &filesystem,
                &entry.info.path,
                &content,
                params.max_line_length,
                params.context_lines,
                params.max_matches_per_file,
                max_file_bytes,
                &mut scanned_bytes,
                &mut page,
                &self.inner.operations,
                &params.context.operation_id,
            ) {
                Ok(()) => {}
                Err(ResourceError::Unsupported) => {
                    page.matches.truncate(checkpoint.0);
                    (page.matched, page.encoded_bytes, page.byte_limited) =
                        (checkpoint.1, checkpoint.2, checkpoint.3);
                }
                Err(error) => return Err(error),
            }
            Ok(params.max_files.is_none_or(|max| scanned_files < max))
        };
        let omitted = if single_file {
            search_entry(FileListEntry {
                relative_path: params.root.path.rsplit('/').next().unwrap_or("").to_owned(),
                info: file_info(&params.root, &metadata),
            })?;
            0
        } else {
            walk_entries(
                &filesystem,
                &params.root,
                WalkOptions {
                    max_depth: MAX_TRAVERSAL_DEPTH,
                    include_hidden: params.include_hidden,
                    respect_git_ignore: params.respect_git_ignore,
                },
                &self.inner.operations,
                &params.context.operation_id,
                search_entry,
            )?
        };
        if page.byte_limited && page.matches.is_empty() {
            return Err(ResourceError::OutputLimit);
        }
        Ok(FileSearchResult {
            has_more: page.matched > params.offset.saturating_add(page.matches.len() as u64),
            matches: page.matches,
            offset: params.offset,
            omitted_unrepresentable_entries: omitted,
        })
    }

    pub(crate) fn write_text(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileWriteTextParams,
    ) -> Result<(FileInfo, u64), ResourceError> {
        if params.text.contains('\0') {
            return Err(ResourceError::Unsupported);
        }
        let filesystem = Arc::clone(filesystem);
        let input = params.text.as_bytes();
        let current = observe_regular(&filesystem, &params.path)?;
        validate_write_mode(params.mode, current.as_ref())?;
        let final_size = if params.mode == FileWriteMode::Append {
            current.as_ref().map_or(0, std::fs::Metadata::len)
        } else {
            0
        }
        .checked_add(input.len() as u64)
        .ok_or(ResourceError::Limit)?;
        if final_size > filesystem.max_file_bytes {
            return Err(ResourceError::Limit);
        }
        self.check_cancelled(&params.context.operation_id)?;
        let mut candidate = filesystem
            .create_candidate(&params.path)
            .map_err(map_path_error)?;
        candidate
            .reserve_bytes(final_size)
            .map_err(map_path_error)?;
        let mut intended = Sha256::new();
        if params.mode == FileWriteMode::Append {
            let source = filesystem
                .open_regular(&params.path)
                .map_err(map_path_error)?
                .file;
            let prefix = read_file_bounded(
                source,
                filesystem.max_file_bytes,
                &self.inner.operations,
                &params.context.operation_id,
            )?;
            if std::str::from_utf8(&prefix).is_err() || prefix.contains(&0) {
                return Err(ResourceError::Unsupported);
            }
            intended.update(&prefix);
            candidate
                .file
                .write_all(&prefix)
                .map_err(|_| ResourceError::Io)?;
        }
        intended.update(input);
        candidate
            .file
            .write_all(input)
            .map_err(|_| ResourceError::Io)?;
        if let Some(executable) = params.executable {
            set_executable(&candidate.file, executable).map_err(|_| ResourceError::Unsupported)?;
        } else if let Some(metadata) = &current {
            set_permissions_from(&candidate.file, metadata).map_err(|_| ResourceError::Io)?;
        }
        let info = commit_candidate(
            &filesystem,
            &params.path,
            params.mode,
            &mut candidate,
            final_size,
            &format!("{:x}", intended.finalize()),
            || self.check_cancelled(&params.context.operation_id),
        )?;
        Ok((info, input.len() as u64))
    }

    pub(crate) fn mkdir(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileMkdirParams,
    ) -> Result<(FileInfo, u64), ResourceError> {
        let native = crate::device_path::to_native(&params.path.path).map_err(map_path_error)?;
        let mut missing = Vec::new();
        for ancestor in native.ancestors() {
            let is_target = ancestor == native.as_path();
            let metadata = if is_target {
                std::fs::symlink_metadata(ancestor)
            } else {
                std::fs::metadata(ancestor)
            };
            match metadata {
                Ok(metadata) if metadata.is_dir() => break,
                Ok(_) => return Err(ResourceError::Conflict),
                Err(error) if error.kind() == std::io::ErrorKind::NotFound => {
                    if !is_target && std::fs::symlink_metadata(ancestor).is_ok() {
                        return Err(ResourceError::Conflict);
                    }
                    missing.push(ancestor);
                }
                // A non-directory parent can make even the initial target lookup fail.
                Err(error) if error.kind() == std::io::ErrorKind::NotADirectory => {
                    return Err(ResourceError::Conflict);
                }
                Err(error) => return Err(map_path_error(PathError::from_io(error))),
            }
        }
        if missing.is_empty() && !params.exist_ok {
            return Err(ResourceError::Conflict);
        }
        if !params.parents && missing.len() > 1 {
            return Err(ResourceError::NotFound);
        }
        let mut created = 0;
        for path in missing.into_iter().rev() {
            self.check_cancelled(&params.context.operation_id)?;
            let path = EIPPath {
                path: crate::device_path::from_native(path).map_err(map_path_error)?,
            };
            let (parent, name) = filesystem.open_parent(&path).map_err(map_path_error)?;
            parent
                .create_dir(name)
                .map_err(|error| map_path_error(PathError::from_io(error)))?;
            created += 1;
        }
        let metadata = filesystem
            .metadata(&params.path, false)
            .map_err(map_path_error)?;
        if !metadata.is_dir() {
            return Err(ResourceError::Conflict);
        }
        Ok((file_info(&params.path, &metadata), created))
    }

    pub(crate) fn patch_text(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FilePatchTextParams,
    ) -> Result<(FileInfo, u64), ResourceError> {
        if params.patch_format != "unified_diff" || params.patch.contains('\0') {
            return Err(ResourceError::Invalid);
        }
        let filesystem = Arc::clone(filesystem);
        if params.patch.len() as u64 > filesystem.max_file_bytes {
            return Err(ResourceError::Limit);
        }
        let target = filesystem
            .resolve_target(&params.path)
            .map_err(map_path_error)?;
        let opened = filesystem.open_regular(&target).map_err(map_path_error)?;
        let mut candidate = filesystem
            .create_candidate(&target)
            .map_err(map_path_error)?;
        let max_bytes = filesystem.max_file_bytes;
        let mut output_bytes = 0_u64;
        let mut digest = Sha256::new();
        let mut pending = Vec::with_capacity(64 * 1024);
        let mut flush = |chunk: &[u8]| {
            candidate
                .reserve_bytes(chunk.len() as u64)
                .map_err(map_path_error)?;
            candidate
                .file
                .write_all(chunk)
                .map_err(|_| ResourceError::Io)
        };
        let hunks = apply_unified_diff(
            BufReader::new(opened.file),
            &params.patch,
            max_bytes,
            || self.check_cancelled(&params.context.operation_id),
            |chunk| {
                output_bytes = output_bytes
                    .checked_add(chunk.len() as u64)
                    .ok_or(ResourceError::Limit)?;
                if output_bytes > max_bytes {
                    return Err(ResourceError::Limit);
                }
                digest.update(chunk);
                pending.extend_from_slice(chunk);
                if pending.len() >= 64 * 1024 {
                    flush(&pending)?;
                    pending.clear();
                }
                Ok(())
            },
        )?;
        flush(&pending)?;
        set_permissions_from(&candidate.file, &opened.metadata).map_err(|_| ResourceError::Io)?;
        let expected_digest = format!("{:x}", digest.finalize());
        let mut info = commit_candidate(
            &filesystem,
            &target,
            FileWriteMode::Replace,
            &mut candidate,
            output_bytes,
            &expected_digest,
            || self.check_cancelled(&params.context.operation_id),
        )?;
        info.path = params.path.clone();
        Ok((info, hunks))
    }

    pub(crate) fn copy(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileCopyParams,
    ) -> Result<(FileInfo, u64), ResourceError> {
        let source_filesystem = Arc::clone(filesystem);
        let destination_filesystem = Arc::clone(filesystem);
        let mut source = source_filesystem
            .open_regular(&params.source)
            .map_err(map_path_error)?;
        let destination = observe_regular(&destination_filesystem, &params.destination)?;
        if destination.is_some() && !params.replace {
            return Err(ResourceError::Conflict);
        }
        if source.metadata.len() > destination_filesystem.max_file_bytes {
            return Err(ResourceError::Limit);
        }
        let mut candidate = destination_filesystem
            .create_candidate(&params.destination)
            .map_err(map_path_error)?;
        let (bytes, expected_digest) = copy_with_digest(
            &mut source.file,
            &mut candidate,
            destination_filesystem.max_file_bytes,
            &self.inner.operations,
            &params.context.operation_id,
        )?;
        set_permissions_from(&candidate.file, &source.metadata).map_err(|_| ResourceError::Io)?;
        let info = commit_candidate(
            &destination_filesystem,
            &params.destination,
            if params.replace {
                FileWriteMode::Upsert
            } else {
                FileWriteMode::Create
            },
            &mut candidate,
            bytes,
            &expected_digest,
            || self.check_cancelled(&params.context.operation_id),
        )?;
        Ok((info, bytes))
    }

    pub(crate) fn move_path(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileMoveParams,
    ) -> Result<FileInfo, ResourceError> {
        let filesystem = Arc::clone(filesystem);
        let destination = match filesystem.metadata(&params.destination, false) {
            Ok(metadata) => Some(metadata),
            Err(PathError::NotFound) => None,
            Err(error) => return Err(map_path_error(error)),
        };
        if destination.is_some() && !params.replace {
            return Err(ResourceError::Conflict);
        }
        self.check_cancelled(&params.context.operation_id)?;
        filesystem
            .rename(&params.source, &params.destination, params.replace)
            .map_err(map_path_error)?;
        let metadata = filesystem
            .metadata(&params.destination, false)
            .map_err(|_| ResourceError::UnknownOutcome)?;
        Ok(file_info(&params.destination, &metadata))
    }

    pub(crate) fn remove(
        &self,
        filesystem: &Arc<DeviceFilesystem>,
        params: &FileRemoveParams,
    ) -> Result<u64, ResourceError> {
        let filesystem = Arc::clone(filesystem);
        let relative = filesystem
            .resolve_entry(&params.path)
            .map_err(map_path_error)?;
        if relative.parent().is_none() || params.max_entries == 0 {
            return Err(ResourceError::Denied);
        }
        let metadata = filesystem
            .metadata(&params.path, false)
            .map_err(map_path_error)?;
        let info = file_info(&params.path, &metadata);
        if info.kind != params.expected_kind {
            return Err(ResourceError::Conflict);
        }
        if metadata.is_dir() {
            if params.recursive {
                let plan = build_remove_plan(
                    &relative,
                    params.max_entries.min(MAX_TRAVERSAL_ENTRIES as u64),
                    &self.inner.operations,
                    &params.context.operation_id,
                )?;
                let mut removed = 0_u64;
                for entry in plan {
                    let step = (|| {
                        self.check_cancelled(&params.context.operation_id)?;
                        let current = std::fs::symlink_metadata(&entry.relative)
                            .map_err(|_| ResourceError::Conflict)?;
                        let current_is_directory =
                            current.is_dir() && !current.file_type().is_symlink();
                        if current_is_directory != entry.directory {
                            return Err(ResourceError::Conflict);
                        }
                        if entry.directory {
                            filesystem
                                .remove_dir(&entry.relative)
                                .map_err(map_path_error)?;
                        } else {
                            filesystem
                                .remove_file(&entry.relative)
                                .map_err(map_path_error)?;
                        }
                        Ok(())
                    })();
                    if let Err(cause) = step {
                        return Err(if removed == 0 {
                            cause
                        } else {
                            ResourceError::PartialRemove {
                                removed_entries: removed,
                                cause: Box::new(cause),
                            }
                        });
                    }
                    removed += 1;
                }
                Ok(removed)
            } else {
                self.check_cancelled(&params.context.operation_id)?;
                filesystem.remove_dir(&relative).map_err(map_path_error)?;
                Ok(1)
            }
        } else {
            self.check_cancelled(&params.context.operation_id)?;
            filesystem.remove_file(&relative).map_err(map_path_error)?;
            Ok(1)
        }
    }

    fn response_item_limit(&self) -> u64 {
        self.inner
            .max_inline_bytes
            .min(
                self.page_response_bytes
                    .saturating_sub(RESPONSE_RESERVE_BYTES),
            )
            .max(1)
    }

    fn check_cancelled(&self, operation_id: &str) -> Result<(), ResourceError> {
        check_operation(&self.inner.operations, operation_id)
    }
}

fn observe_regular(
    filesystem: &Arc<DeviceFilesystem>,
    path: &EIPPath,
) -> Result<Option<std::fs::Metadata>, ResourceError> {
    match filesystem.metadata(path, false) {
        Ok(metadata) if metadata.file_type().is_symlink() => return Err(ResourceError::Denied),
        Ok(metadata) if !metadata.is_file() => return Err(ResourceError::Denied),
        Ok(_) => {}
        Err(PathError::NotFound) => return Ok(None),
        Err(error) => return Err(map_path_error(error)),
    }
    let opened = filesystem.open_regular(path).map_err(map_path_error)?;
    Ok(Some(opened.metadata))
}

fn validate_write_mode(
    mode: FileWriteMode,
    current: Option<&std::fs::Metadata>,
) -> Result<(), ResourceError> {
    match mode {
        FileWriteMode::Create if current.is_some() => Err(ResourceError::Conflict),
        FileWriteMode::Replace | FileWriteMode::Append if current.is_none() => {
            Err(ResourceError::NotFound)
        }
        _ => Ok(()),
    }
}

fn commit_candidate(
    filesystem: &Arc<DeviceFilesystem>,
    path: &EIPPath,
    mode: FileWriteMode,
    candidate: &mut StagedCandidate,
    expected_size: u64,
    expected_digest: &str,
    mut check: impl FnMut() -> Result<(), ResourceError>,
) -> Result<FileInfo, ResourceError> {
    check()?;
    if !candidate
        .verify_complete(expected_size)
        .map_err(map_path_error)?
    {
        return Err(ResourceError::Conflict);
    }
    candidate
        .file
        .seek(SeekFrom::Start(0))
        .map_err(|_| ResourceError::Io)?;
    let mut hasher = Sha256::new();
    let mut buffer = [0_u8; 64 * 1024];
    let mut reader = (&mut candidate.file).take(expected_size.saturating_add(1));
    loop {
        check()?;
        let read = reader.read(&mut buffer).map_err(|_| ResourceError::Io)?;
        if read == 0 {
            break;
        }
        hasher.update(&buffer[..read]);
    }
    // Exactly the one-byte growth probe must remain after a complete read.
    if reader.limit() != 1 || format!("{:x}", hasher.finalize()) != expected_digest {
        return Err(ResourceError::Conflict);
    }
    let replace = match mode {
        FileWriteMode::Create => false,
        FileWriteMode::Replace | FileWriteMode::Append => {
            validate_write_mode(mode, observe_regular(filesystem, path)?.as_ref())?;
            true
        }
        FileWriteMode::Upsert => {
            let _ = observe_regular(filesystem, path)?;
            true
        }
    };
    check()?;
    filesystem
        .publish_candidate(candidate, path, replace)
        .map_err(map_path_error)?;
    let opened = filesystem
        .open_regular(path)
        .map_err(|_| ResourceError::UnknownOutcome)?;
    Ok(file_info(path, &opened.metadata))
}

fn copy_with_digest(
    source: &mut std::fs::File,
    destination: &mut StagedCandidate,
    max_bytes: u64,
    operations: &OperationLedger,
    operation_id: &str,
) -> Result<(u64, String), ResourceError> {
    let mut total = 0_u64;
    let mut hasher = Sha256::new();
    let mut buffer = [0_u8; 64 * 1024];
    loop {
        check_operation(operations, operation_id)?;
        let read = source.read(&mut buffer).map_err(|_| ResourceError::Io)?;
        if read == 0 {
            break;
        }
        let next = total.checked_add(read as u64).ok_or(ResourceError::Limit)?;
        if next > max_bytes {
            return Err(ResourceError::Limit);
        }
        destination
            .reserve_bytes(read as u64)
            .map_err(map_path_error)?;
        destination
            .file
            .write_all(&buffer[..read])
            .map_err(|_| ResourceError::Io)?;
        hasher.update(&buffer[..read]);
        total = next;
    }
    Ok((total, format!("{:x}", hasher.finalize())))
}

fn check_operation(operations: &OperationLedger, operation_id: &str) -> Result<(), ResourceError> {
    match operations.interruption(operation_id) {
        Some(OperationInterruption::Cancelled) => Err(ResourceError::Cancelled),
        Some(OperationInterruption::TimedOut) => Err(ResourceError::Timeout),
        None => Ok(()),
    }
}

fn build_remove_plan(
    root: &Path,
    max_entries: u64,
    operations: &OperationLedger,
    operation_id: &str,
) -> Result<Vec<RemovePlanEntry>, ResourceError> {
    if max_entries == 0 {
        return Err(ResourceError::Limit);
    }
    let mut pending = vec![(root.to_path_buf(), 0_u32, false)];
    let mut plan = Vec::new();
    let mut discovered = 0_u64;
    while let Some((relative, depth, expanded)) = pending.pop() {
        check_operation(operations, operation_id)?;
        if expanded {
            plan.push(RemovePlanEntry {
                relative,
                directory: true,
            });
            continue;
        }
        discovered = discovered.checked_add(1).ok_or(ResourceError::Limit)?;
        if discovered > max_entries || discovered > MAX_TRAVERSAL_ENTRIES as u64 {
            return Err(ResourceError::Limit);
        }
        let metadata = std::fs::symlink_metadata(&relative).map_err(|_| ResourceError::Conflict)?;
        if !metadata.is_dir() || metadata.file_type().is_symlink() {
            plan.push(RemovePlanEntry {
                relative,
                directory: false,
            });
            continue;
        }
        let reader = std::fs::read_dir(&relative).map_err(|_| ResourceError::Io)?;
        let pending_entries = pending.iter().filter(|(_, _, expanded)| !expanded).count() as u64;
        let remaining = max_entries
            .min(MAX_TRAVERSAL_ENTRIES as u64)
            .saturating_sub(discovered)
            .saturating_sub(pending_entries);
        let mut children = Vec::new();
        for entry in reader {
            let entry = entry.map_err(|_| ResourceError::Io)?;
            if children.len() as u64 >= remaining {
                return Err(ResourceError::Limit);
            }
            children.push(relative.join(entry.file_name()));
        }
        if depth >= MAX_TRAVERSAL_DEPTH && !children.is_empty() {
            return Err(ResourceError::Limit);
        }
        children.sort();
        pending.push((relative, depth, true));
        pending.extend(
            children
                .into_iter()
                .rev()
                .map(|child| (child, depth + 1, false)),
        );
    }
    Ok(plan)
}

fn walk_entries<F>(
    filesystem: &Arc<DeviceFilesystem>,
    root: &EIPPath,
    options: WalkOptions,
    operations: &OperationLedger,
    operation_id: &str,
    mut visit: F,
) -> Result<u64, ResourceError>
where
    F: FnMut(FileListEntry) -> Result<bool, ResourceError>,
{
    let root_relative = filesystem.resolve_followed(root).map_err(map_path_error)?;
    let mut ignore_specs = Arc::new(Vec::new());
    if options.respect_git_ignore {
        let mut ancestors = root_relative.ancestors().collect::<Vec<_>>();
        ancestors.reverse();
        for ancestor in ancestors {
            if ancestor == root_relative {
                break;
            }
            ignore_specs = extend_ignore_specs(ancestor, ignore_specs)?;
        }
    }
    let (mut pending, mut omitted) = read_children_counting(
        &root_relative,
        "",
        1,
        options.include_hidden,
        options.respect_git_ignore,
        ignore_specs,
        MAX_TRAVERSAL_ENTRIES,
    )?;
    pending.reverse();
    let mut discovered = 0_usize;
    while let Some((relative, relative_path, depth, ignore_specs, _)) = pending.pop() {
        check_operation(operations, operation_id)?;
        discovered = discovered.checked_add(1).ok_or(ResourceError::Limit)?;
        if discovered > MAX_TRAVERSAL_ENTRIES {
            return Err(ResourceError::Limit);
        }
        let path = EIPPath {
            path: join_logical(&root.path, &relative_path),
        };
        let metadata = match filesystem.metadata(&path, false) {
            Ok(metadata) => metadata,
            Err(PathError::Denied) => continue,
            Err(error) => return Err(map_path_error(error)),
        };
        let directory = metadata.is_dir() && !metadata.file_type().is_symlink();
        let info = file_info(&path, &metadata);
        if !visit(FileListEntry {
            relative_path: relative_path.clone(),
            info,
        })? {
            break;
        }
        if directory && depth < options.max_depth {
            let remaining = MAX_TRAVERSAL_ENTRIES
                .saturating_sub(discovered)
                .saturating_sub(pending.len());
            let (mut children, skipped) = read_children_counting(
                &relative,
                &relative_path,
                depth + 1,
                options.include_hidden,
                options.respect_git_ignore,
                ignore_specs,
                remaining,
            )?;
            omitted = omitted.saturating_add(skipped);
            children.reverse();
            pending.extend(children);
        }
    }
    Ok(omitted)
}

#[allow(clippy::too_many_arguments)]
fn read_children_counting(
    directory: &Path,
    prefix: &str,
    depth: u32,
    include_hidden: bool,
    respect_git_ignore: bool,
    ignore_specs: IgnoreStack,
    max_children: usize,
) -> Result<(Vec<TraversalEntry>, u64), ResourceError> {
    let ignore_specs = if respect_git_ignore {
        extend_ignore_specs(directory, ignore_specs)?
    } else {
        ignore_specs
    };
    let reader =
        std::fs::read_dir(directory).map_err(|error| map_path_error(PathError::from_io(error)))?;
    let mut children = Vec::new();
    let mut omitted = 0_u64;
    for entry in reader {
        let entry = entry.map_err(|_| ResourceError::Io)?;
        let Ok(name) = entry.file_name().into_string() else {
            omitted = omitted.saturating_add(1);
            continue;
        };
        if name.contains('/') || name.contains('\0') {
            omitted = omitted.saturating_add(1);
            continue;
        }
        if !include_hidden && name.starts_with('.') {
            continue;
        }
        let child_relative = directory.join(&name);
        let relative_path = if prefix.is_empty() {
            name
        } else {
            format!("{prefix}/{name}")
        };
        let is_directory = entry.file_type().map_err(|_| ResourceError::Io)?.is_dir();
        if respect_git_ignore && is_git_ignored(&child_relative, is_directory, &ignore_specs) {
            continue;
        }
        if children.len() >= max_children {
            return Err(ResourceError::Limit);
        }
        children.push((
            child_relative,
            relative_path,
            depth,
            ignore_specs.clone(),
            is_directory,
        ));
    }
    // Compare subtrees with their separator so DFS yields files in bytewise path order.
    children.sort_by(|left, right| {
        left.1
            .bytes()
            .chain(left.4.then_some(b'/'))
            .cmp(right.1.bytes().chain(right.4.then_some(b'/')))
    });
    Ok((children, omitted))
}

fn extend_ignore_specs(
    directory: &Path,
    ignore_specs: IgnoreStack,
) -> Result<IgnoreStack, ResourceError> {
    let path = directory.join(".gitignore");
    if !std::fs::symlink_metadata(&path).is_ok_and(|metadata| metadata.is_file()) {
        return Ok(ignore_specs);
    }
    let mut options = std::fs::OpenOptions::new();
    options.read(true);
    #[cfg(unix)]
    {
        use std::os::unix::fs::OpenOptionsExt;
        options.custom_flags(libc::O_NOFOLLOW | libc::O_NONBLOCK);
    }
    #[cfg(windows)]
    {
        use std::os::windows::fs::OpenOptionsExt;
        options.custom_flags(windows_sys::Win32::Storage::FileSystem::FILE_FLAG_OPEN_REPARSE_POINT);
    }
    let Ok(file) = options.open(&path) else {
        return Ok(ignore_specs);
    };
    if !file.metadata().is_ok_and(|metadata| metadata.is_file()) {
        return Ok(ignore_specs);
    }
    let mut bytes = Vec::new();
    file.take(MAX_GIT_IGNORE_BYTES + 1)
        .read_to_end(&mut bytes)
        .map_err(|_| ResourceError::Io)?;
    if bytes.len() as u64 > MAX_GIT_IGNORE_BYTES {
        return Ok(ignore_specs);
    }
    let text = String::from_utf8_lossy(&bytes);
    let mut builder = GitignoreBuilder::new("");
    let mut invalid_count = 0;
    let mut invalid_lines = Vec::new();
    for (index, line) in text.lines().enumerate() {
        if builder.add_line(None, line).is_err() {
            // A rejected line is not added to the builder; retain every valid rule.
            invalid_count += 1;
            if invalid_lines.len() < 10 {
                invalid_lines.push(index + 1);
            }
        }
    }
    if invalid_count > 0 {
        let record = serde_json::json!({
            "level": "warning",
            "event": "a13n-envd.gitignore_invalid_pattern",
            "path": path.to_string_lossy(),
            "invalid_count": invalid_count,
            "lines": invalid_lines,
            "action": "Skipped invalid rules; remaining rules remain active.",
        });
        eprintln!("{record}");
    }
    let matcher = builder.build().map_err(|_| ResourceError::Invalid)?;
    let mut extended = Vec::with_capacity(ignore_specs.len() + 1);
    extended.extend(ignore_specs.iter().cloned());
    extended.push(Arc::new(IgnoreSpec {
        base: directory.to_path_buf(),
        matcher,
    }));
    Ok(Arc::new(extended))
}

fn is_git_ignored(path: &Path, is_directory: bool, specs: &IgnoreStack) -> bool {
    if path.components().any(|part| part.as_os_str() == ".git") {
        return true;
    }
    let mut ignored = false;
    for spec in specs.iter() {
        let Ok(candidate) = path.strip_prefix(&spec.base) else {
            continue;
        };
        let matched = spec.matcher.matched(candidate, is_directory);
        if matched.is_ignore() {
            ignored = true;
        } else if matched.is_whitelist() {
            ignored = false;
        }
    }
    ignored
}

fn join_logical(root: &str, relative: &str) -> String {
    if root.ends_with('/') {
        format!("{root}{relative}")
    } else {
        format!("{root}/{relative}")
    }
}

struct TextSelection {
    text: String,
    lines_read: u64,
    has_more: bool,
    truncated_lines: Vec<u64>,
}

struct LinePreview {
    text: String,
    terminated: bool,
    truncated: bool,
}

fn read_file_bounded(
    mut file: std::fs::File,
    max_bytes: u64,
    operations: &OperationLedger,
    operation_id: &str,
) -> Result<Vec<u8>, ResourceError> {
    let mut bytes = Vec::new();
    let mut buffer = [0_u8; 64 * 1024];
    loop {
        check_operation(operations, operation_id)?;
        let read = file.read(&mut buffer).map_err(|_| ResourceError::Io)?;
        if read == 0 {
            return Ok(bytes);
        }
        let next = (bytes.len() as u64)
            .checked_add(read as u64)
            .ok_or(ResourceError::Limit)?;
        if next > max_bytes {
            return Err(ResourceError::Limit);
        }
        bytes.extend_from_slice(&buffer[..read]);
    }
}

fn read_text_selection(
    file: std::fs::File,
    line_offset: u64,
    line_limit: u64,
    max_line_length: u64,
    max_bytes: u64,
    operations: &OperationLedger,
    operation_id: &str,
) -> Result<TextSelection, ResourceError> {
    let max_chars = usize::try_from(max_line_length).map_err(|_| ResourceError::Limit)?;
    let mut reader = BufReader::new(file);
    let mut text = String::new();
    let mut line_index = 0_u64;
    let mut lines_read = 0_u64;
    let mut truncated_lines = Vec::new();
    let mut has_more = false;
    loop {
        if line_index >= line_offset && (lines_read == line_limit || text.len() as u64 == max_bytes)
        {
            check_operation(operations, operation_id)?;
            has_more = reader.read(&mut [0]).map_err(|_| ResourceError::Io)? != 0;
            break;
        }
        let Some(line) = read_line_preview(&mut reader, max_chars, operations, operation_id)?
        else {
            break;
        };
        if line_index < line_offset {
            line_index += 1;
            continue;
        }
        let required = line.text.len() as u64 + u64::from(line.terminated);
        if (text.len() as u64).saturating_add(required) > max_bytes {
            if lines_read == 0 {
                return Err(ResourceError::OutputLimit);
            }
            has_more = true;
            break;
        }
        text.push_str(&line.text);
        if line.terminated {
            text.push('\n');
        }
        if line.truncated {
            truncated_lines.push(line_index + 1);
        }
        line_index += 1;
        lines_read += 1;
    }
    Ok(TextSelection {
        text,
        lines_read,
        has_more,
        truncated_lines,
    })
}

fn read_line_preview<R: BufRead>(
    reader: &mut R,
    max_chars: usize,
    operations: &OperationLedger,
    operation_id: &str,
) -> Result<Option<LinePreview>, ResourceError> {
    let capture_limit = max_chars
        .checked_mul(4)
        .and_then(|value| value.checked_add(4))
        .ok_or(ResourceError::Limit)?;
    let mut captured = Vec::new();
    let mut saw_line = false;
    let mut terminated = false;
    let mut overflow = false;
    let mut utf8_tail = Vec::new();
    loop {
        check_operation(operations, operation_id)?;
        let available = reader.fill_buf().map_err(|_| ResourceError::Io)?;
        if available.is_empty() {
            break;
        }
        let newline = available.iter().position(|byte| *byte == b'\n');
        let consumed = newline.map_or(available.len(), |position| position + 1);
        let content_end = newline.unwrap_or(consumed);
        let content = &available[..content_end];
        if content.contains(&0) {
            return Err(ResourceError::Unsupported);
        }
        let mut validation = std::mem::take(&mut utf8_tail);
        validation.extend_from_slice(content);
        match std::str::from_utf8(&validation) {
            Ok(_) => {}
            Err(error) if error.error_len().is_none() => {
                utf8_tail.extend_from_slice(&validation[error.valid_up_to()..]);
            }
            Err(_) => return Err(ResourceError::Unsupported),
        }
        if newline.is_some() && !utf8_tail.is_empty() {
            return Err(ResourceError::Unsupported);
        }
        saw_line |= !content.is_empty() || newline.is_some();
        let remaining = capture_limit.saturating_sub(captured.len());
        let retained = remaining.min(content.len());
        captured.extend_from_slice(&content[..retained]);
        overflow |= retained < content.len();
        reader.consume(consumed);
        if newline.is_some() {
            terminated = true;
            break;
        }
    }
    if !utf8_tail.is_empty() {
        return Err(ResourceError::Unsupported);
    }
    if !saw_line {
        return Ok(None);
    }
    let valid_length = match std::str::from_utf8(&captured) {
        Ok(_) => captured.len(),
        Err(error) if overflow && error.error_len().is_none() => error.valid_up_to(),
        Err(_) => return Err(ResourceError::Unsupported),
    };
    let valid =
        std::str::from_utf8(&captured[..valid_length]).map_err(|_| ResourceError::Unsupported)?;
    let end = valid
        .char_indices()
        .nth(max_chars)
        .map_or(valid.len(), |(index, _)| index);
    Ok(Some(LinePreview {
        text: valid[..end].to_owned(),
        terminated,
        truncated: overflow || end < valid.len(),
    }))
}

impl<T: Serialize> PageCollector<T> {
    fn new(offset: u64, max_results: u32, max_bytes: u64) -> Self {
        let keep = offset
            .saturating_add(max_results as u64)
            .saturating_add(1)
            .min(MAX_TRAVERSAL_ENTRIES as u64) as usize;
        Self {
            offset,
            max_results: max_results as usize,
            max_bytes,
            keep,
            matched: 0,
            items: BTreeMap::new(),
        }
    }

    fn push(&mut self, key: Vec<u8>, item: T) -> Result<(), ResourceError> {
        self.matched = self.matched.checked_add(1).ok_or(ResourceError::Limit)?;
        if self.matched > MAX_TRAVERSAL_ENTRIES as u64 {
            return Err(ResourceError::Limit);
        }
        if self.keep == 0 {
            return Ok(());
        }
        self.items.insert(key, item);
        if self.items.len() > self.keep {
            self.items.pop_last();
        }
        Ok(())
    }

    fn finish(self) -> Result<(Vec<T>, bool), ResourceError> {
        let mut selected = Vec::new();
        let mut encoded = 0_u64;
        let skip = usize::try_from(self.offset).unwrap_or(usize::MAX);
        for item in self.items.into_values().skip(skip) {
            if selected.len() >= self.max_results {
                break;
            }
            let size = serde_json::to_vec(&item)
                .map_err(|_| ResourceError::Internal)?
                .len() as u64;
            let size = size + u64::from(!selected.is_empty()); // comma between entries
            if encoded.saturating_add(size) > self.max_bytes {
                if selected.is_empty() {
                    return Err(ResourceError::OutputLimit);
                }
                break;
            }
            encoded += size;
            selected.push(item);
        }
        let consumed = self.offset.saturating_add(selected.len() as u64);
        Ok((selected, self.matched > consumed))
    }
}

struct PathMatcher {
    alternatives: Vec<(globset::GlobMatcher, bool)>,
}

impl PathMatcher {
    fn new(pattern: &str, field: &'static str) -> Result<Self, ResourceError> {
        let alternatives = expand_glob(pattern, field)?
            .iter()
            .map(|pattern| {
                let normalized = pattern.strip_prefix('/').unwrap_or(pattern);
                GlobBuilder::new(normalized)
                    .literal_separator(true)
                    .build()
                    .map_err(|_| ResourceError::InvalidInput {
                        field,
                        reason: "invalid_glob",
                    })
                    .map(|glob| {
                        (
                            glob.compile_matcher(),
                            !pattern.starts_with('/') && !pattern.contains('/'),
                        )
                    })
            })
            .collect::<Result<Vec<_>, _>>()?;
        Ok(Self { alternatives })
    }

    fn matches(&self, path: &str) -> bool {
        self.alternatives.iter().any(|(matcher, basename)| {
            matcher.is_match(if *basename {
                path.rsplit('/').next().unwrap_or(path)
            } else {
                path
            })
        })
    }
}

fn is_hidden_path(path: &str) -> bool {
    path.split('/').any(|component| component.starts_with('.'))
}

fn expand_glob(pattern: &str, field: &'static str) -> Result<Vec<String>, ResourceError> {
    let invalid = || ResourceError::InvalidInput {
        field,
        reason: "invalid_glob",
    };
    if pattern.strip_prefix('/').unwrap_or(pattern).is_empty()
        || pattern.len() > 16 * 1024
        || pattern.contains('\\')
    {
        return Err(invalid());
    }
    let mut expanded = vec![String::new()];
    let mut rest = pattern;
    while !rest.is_empty() {
        let end = rest.find(['{', '}', '[']).unwrap_or(rest.len());
        let prefix = &rest[..end];
        for value in &mut expanded {
            value.push_str(prefix);
        }
        rest = &rest[end..];
        if rest.is_empty() {
            break;
        }
        if rest.starts_with('[') {
            let mut start = 1;
            if rest[start..].starts_with(['!', '^']) {
                start += 1;
            }
            if rest[start..].starts_with(']') {
                start += 1;
            }
            let end = start + rest[start..].find(']').ok_or_else(invalid)?;
            if rest[..end].contains('/') {
                return Err(invalid());
            }
            for value in &mut expanded {
                value.push_str(&rest[..=end]);
            }
            rest = &rest[end + 1..];
            continue;
        }
        if rest.starts_with('}') {
            return Err(invalid());
        }
        let end = rest.find('}').ok_or_else(invalid)?;
        let body = &rest[1..end];
        let choices: Vec<_> = body.split(',').collect();
        if body.contains('{')
            || choices.len() < 2
            || choices.iter().any(|v| v.is_empty())
            || expanded.len() * choices.len() > 256
        {
            return Err(invalid());
        }
        expanded = expanded
            .iter()
            .flat_map(|prefix| {
                choices
                    .iter()
                    .map(move |choice| format!("{prefix}{choice}"))
            })
            .collect();
        rest = &rest[end + 1..];
    }
    if expanded.iter().any(|pattern| {
        pattern
            .split('/')
            .any(|segment| segment.contains("**") && segment != "**")
    }) {
        return Err(invalid());
    }
    Ok(expanded)
}

enum ContentMatcher {
    Literal(String),
    Regex(Regex),
}

impl ContentMatcher {
    fn new(mode: SearchMode, query: &str, case_sensitive: bool) -> Result<Self, ResourceError> {
        if query.is_empty() {
            return Err(ResourceError::InvalidInput {
                field: "query",
                reason: "empty_pattern",
            });
        }
        if query.len() > MAX_PATTERN_BYTES {
            return Err(ResourceError::InvalidInput {
                field: "query",
                reason: "pattern_too_large",
            });
        }
        match mode {
            SearchMode::Literal if case_sensitive => Ok(Self::Literal(query.to_owned())),
            SearchMode::Literal => Regex::new(&format!("(?i:{})", regex::escape(query)))
                .map(Self::Regex)
                .map_err(|_| ResourceError::InvalidInput {
                    field: "query",
                    reason: "invalid_regex",
                }),
            SearchMode::Regex => {
                let pattern = if case_sensitive {
                    query.to_owned()
                } else {
                    format!("(?i:{query})")
                };
                Regex::new(&pattern)
                    .map(Self::Regex)
                    .map_err(|_| ResourceError::InvalidInput {
                        field: "query",
                        reason: "invalid_regex",
                    })
            }
        }
    }

    fn matches(&self, line: &str) -> bool {
        match self {
            Self::Literal(query) => line.contains(query),
            Self::Regex(regex) => regex.is_match(line),
        }
    }
}

fn truncate_chars(value: &str, max_chars: usize) -> (&str, bool) {
    match value.char_indices().nth(max_chars) {
        Some((end, _)) => (&value[..end], true),
        None => (value, false),
    }
}

struct SearchPage {
    matches: Vec<FileSearchMatch>,
    matched: u64,
    encoded_bytes: u64,
    byte_limited: bool,
    offset: u64,
    max_results: u64,
    max_bytes: u64,
}

struct SearchLine {
    number: u64,
    text: String,
    terminated: bool,
    truncated: bool,
    escaped_bytes: u64,
}

impl SearchPage {
    fn observe_match(&mut self) -> bool {
        self.matched += 1;
        let index = self.matched.saturating_sub(self.offset);
        index > 0 && index <= self.max_results && !self.byte_limited
    }

    fn push(
        &mut self,
        path: &EIPPath,
        number: u64,
        radius: u64,
        lines: &VecDeque<SearchLine>,
    ) -> Result<(), ResourceError> {
        if self.byte_limited {
            return Ok(());
        }
        let start = number.saturating_sub(radius).max(1);
        let end = number + radius;
        let preview = lines
            .get((number - lines[0].number) as usize)
            .expect("match within context window");
        let mut item = FileSearchMatch {
            path: path.clone(),
            line_number: number,
            preview: String::new(),
            preview_truncated: preview.truncated,
            context: String::new(),
            context_start_line: start,
        };
        let context = || {
            lines
                .iter()
                .filter(|line| (start..=end).contains(&line.number))
        };
        let context_bytes = context()
            .map(|line| line.escaped_bytes + 2 * u64::from(line.terminated))
            .sum::<u64>();
        // A nonempty context includes the optional field's JSON framing.
        // Count it with a one-byte sentinel before copying the shared lines.
        if context_bytes != 0 {
            item.context.push('x');
        }
        let size = json_size(&item)? + preview.escaped_bytes + context_bytes
            - u64::from(context_bytes != 0);
        let size = size + u64::from(!self.matches.is_empty()); // comma between matches
        item.context.clear();
        if self.encoded_bytes.saturating_add(size) > self.max_bytes {
            self.byte_limited = true;
            return Ok(());
        }
        self.encoded_bytes += size;
        item.preview = preview.text.clone();
        for line in context() {
            item.context.push_str(&line.text);
            if line.terminated {
                item.context.push('\n');
            }
        }
        self.matches.push(item);
        Ok(())
    }
}

fn json_size(value: &impl Serialize) -> Result<u64, ResourceError> {
    struct Count(u64);
    impl Write for Count {
        fn write(&mut self, bytes: &[u8]) -> std::io::Result<usize> {
            self.0 += bytes.len() as u64;
            Ok(bytes.len())
        }

        fn flush(&mut self) -> std::io::Result<()> {
            Ok(())
        }
    }
    let mut size = Count(0);
    serde_json::to_writer(&mut size, value).map_err(|_| ResourceError::Internal)?;
    Ok(size.0)
}

#[allow(clippy::too_many_arguments)]
fn search_file(
    filesystem: &Arc<DeviceFilesystem>,
    path: &EIPPath,
    matcher: &ContentMatcher,
    max_line_length: u64,
    context_lines: u32,
    max_matches_per_file: Option<u32>,
    max_file_bytes: u64,
    operation_scanned: &mut u64,
    page: &mut SearchPage,
    operations: &OperationLedger,
    operation_id: &str,
) -> Result<(), ResourceError> {
    let opened = filesystem.open_regular(path).map_err(map_path_error)?;
    let requested_chars = usize::try_from(max_line_length).map_err(|_| ResourceError::Limit)?;
    let match_limit = max_matches_per_file
        .unwrap_or(MAX_TRAVERSAL_ENTRIES as u32)
        .min(MAX_TRAVERSAL_ENTRIES as u32);
    let mut reader = BufReader::new(opened.file);
    let mut file_scanned = 0_u64;
    let mut line_number = 0_u64;
    let mut matched = 0_u32;
    let radius = u64::from(context_lines);
    let window_size = 2 * radius as usize + 1;
    let mut context = VecDeque::with_capacity(window_size);
    let mut pending = VecDeque::new();
    loop {
        check_operation(operations, operation_id)?;
        let remaining = max_file_bytes
            .saturating_sub(file_scanned)
            .min(MAX_SEARCH_BYTES_PER_OPERATION.saturating_sub(*operation_scanned));
        let Some(mut line_bytes) = read_bounded_search_line(&mut reader, remaining)? else {
            break;
        };
        let read = line_bytes.len() as u64;
        file_scanned += read;
        *operation_scanned += read;
        if line_bytes.contains(&0) {
            return Err(ResourceError::Unsupported);
        }
        let terminated = line_bytes.last() == Some(&b'\n');
        if terminated {
            line_bytes.pop();
        }
        let line = std::str::from_utf8(&line_bytes).map_err(|_| ResourceError::Unsupported)?;
        line_number += 1;
        if matched < match_limit && matcher.matches(line) {
            matched += 1;
            if page.observe_match() {
                pending.push_back(line_number);
            }
        }
        // The ring stores each context line once, no matter how many matching
        // centers share it. After the page/cap, only validate the remaining text.
        if !pending.is_empty()
            || (!page.byte_limited
                && matched < match_limit
                && page.matched < page.offset.saturating_add(page.max_results))
        {
            let (preview, truncated) = truncate_chars(line, requested_chars);
            if context.len() == window_size {
                context.pop_front();
            }
            context.push_back(SearchLine {
                number: line_number,
                text: preview.to_owned(),
                terminated,
                truncated,
                escaped_bytes: json_size(&preview)? - 2,
            });
        }
        if let Some(number) = pending.pop_front_if(|number| *number + radius == line_number) {
            page.push(path, number, radius, &context)?;
        }
    }
    for number in pending {
        page.push(path, number, radius, &context)?;
    }
    Ok(())
}

fn read_bounded_search_line<R: BufRead>(
    reader: &mut R,
    max_bytes: u64,
) -> Result<Option<Vec<u8>>, ResourceError> {
    let max_bytes = usize::try_from(max_bytes).unwrap_or(usize::MAX);
    let mut line = Vec::new();
    loop {
        let available = reader.fill_buf().map_err(|_| ResourceError::Io)?;
        if available.is_empty() {
            return if line.is_empty() {
                Ok(None)
            } else {
                Ok(Some(line))
            };
        }
        let consumed = available
            .iter()
            .position(|byte| *byte == b'\n')
            .map_or(available.len(), |index| index + 1);
        if consumed > max_bytes.saturating_sub(line.len()) {
            return Err(ResourceError::Limit);
        }
        line.extend_from_slice(&available[..consumed]);
        reader.consume(consumed);
        if line.last() == Some(&b'\n') {
            return Ok(Some(line));
        }
    }
}

struct PatchInput<R> {
    reader: R,
    remaining: u64,
    validation: Vec<u8>,
}

impl<R: BufRead> PatchInput<R> {
    fn line(
        &mut self,
        check: &impl Fn() -> Result<(), ResourceError>,
        mut consume: impl FnMut(&[u8]) -> Result<(), ResourceError>,
    ) -> Result<bool, ResourceError> {
        let mut present = false;
        let mut incomplete = 0;
        loop {
            check()?;
            let available = self.reader.fill_buf().map_err(|_| ResourceError::Io)?;
            if available.is_empty() {
                return if incomplete == 0 {
                    Ok(present)
                } else {
                    Err(ResourceError::Unsupported)
                };
            }
            let newline = available.iter().position(|byte| *byte == b'\n');
            let chunk = &available[..newline.map_or(available.len(), |index| index + 1)];
            self.remaining = self
                .remaining
                .checked_sub(chunk.len() as u64)
                .ok_or(ResourceError::Limit)?;
            if chunk.contains(&0) {
                return Err(ResourceError::Unsupported);
            }
            let bytes = if incomplete == 0 {
                chunk
            } else {
                self.validation.truncate(incomplete);
                self.validation.extend_from_slice(chunk);
                &self.validation
            };
            incomplete = match std::str::from_utf8(bytes) {
                Ok(_) => 0,
                Err(error) if error.error_len().is_none() => {
                    let tail = &bytes[error.valid_up_to()..];
                    let size = tail.len();
                    let mut saved = [0; 3];
                    saved[..size].copy_from_slice(tail);
                    self.validation.clear();
                    self.validation.extend_from_slice(&saved[..size]);
                    size
                }
                Err(_) => return Err(ResourceError::Unsupported),
            };
            consume(chunk)?;
            let read = chunk.len();
            self.reader.consume(read);
            present = true;
            if newline.is_some() {
                return Ok(true);
            }
        }
    }
}

fn apply_unified_diff(
    source: impl BufRead,
    patch: &str,
    max_source_bytes: u64,
    check: impl Fn() -> Result<(), ResourceError>,
    mut output: impl FnMut(&[u8]) -> Result<(), ResourceError>,
) -> Result<u64, ResourceError> {
    let mut source = PatchInput {
        reader: source,
        remaining: max_source_bytes,
        validation: Vec::new(),
    };
    let mut patch_lines = patch.split_inclusive('\n').peekable();
    for prefix in ["--- ", "+++ "] {
        if patch_lines
            .peek()
            .is_some_and(|line| line.starts_with(prefix))
        {
            patch_lines.next();
        }
    }
    let mut output_lines = 0_usize;
    let mut output_ended = false;
    let mut source_index = 0_usize;
    let mut hunks = 0_u64;
    while let Some(header) = patch_lines.next() {
        check()?;
        if hunks >= MAX_PATCH_HUNKS {
            return Err(ResourceError::Limit);
        }
        let (old_start, old_count, new_start, new_count) =
            parse_hunk_header(header.trim_end_matches(['\r', '\n']))?;
        let target = if old_count == 0 {
            old_start
        } else {
            old_start.checked_sub(1).ok_or(ResourceError::Invalid)?
        };
        if target < source_index {
            return Err(ResourceError::Conflict);
        }
        while source_index < target {
            if output_ended {
                return Err(ResourceError::Invalid);
            }
            if !source.line(&check, &mut output)? {
                return Err(ResourceError::Conflict);
            }
            output_lines += 1;
            source_index += 1;
        }
        let new_target = if new_count == 0 {
            new_start
        } else {
            new_start.checked_sub(1).ok_or(ResourceError::Invalid)?
        };
        if new_target != output_lines {
            return Err(ResourceError::Invalid);
        }
        hunks += 1;
        let mut observed_old = 0_usize;
        let mut observed_new = 0_usize;
        while let Some(line) = patch_lines.next_if(|line| !line.starts_with("@@ ")) {
            check()?;
            let tag = match line.as_bytes().first().copied() {
                Some(tag @ (b' ' | b'-' | b'+')) if line.len() <= MAX_PATCH_LINE_BYTES => tag,
                _ => return Err(ResourceError::Invalid),
            };
            let mut value = &line[1..];
            if patch_lines
                .next_if(|next| {
                    next.trim_end_matches(['\r', '\n']) == "\\ No newline at end of file"
                })
                .is_some()
            {
                // Only the LF separates the marker. A preceding CR belongs to the file.
                value = value.strip_suffix('\n').ok_or(ResourceError::Invalid)?;
                if value.is_empty() || (tag != b'+' && observed_old + 1 != old_count) {
                    return Err(ResourceError::Invalid);
                }
            }
            if tag != b'+' {
                let mut expected = value.as_bytes();
                if !source.line(&check, |chunk| {
                    expected = expected
                        .strip_prefix(chunk)
                        .ok_or(ResourceError::Conflict)?;
                    Ok(())
                })? || !expected.is_empty()
                {
                    return Err(ResourceError::Conflict);
                }
                source_index += 1;
                observed_old += 1;
            }
            if tag != b'-' {
                if output_ended {
                    return Err(ResourceError::Invalid);
                }
                output_ended = !value.ends_with('\n');
                output(value.as_bytes())?;
                output_lines += 1;
                observed_new += 1;
            }
            if observed_old > old_count || observed_new > new_count {
                return Err(ResourceError::Invalid);
            }
        }
        if observed_old != old_count || observed_new != new_count {
            return Err(ResourceError::Invalid);
        }
    }
    if hunks == 0 {
        return Err(ResourceError::Invalid);
    }
    while source.line(&check, |chunk| {
        if output_ended {
            return Err(ResourceError::Invalid);
        }
        output(chunk)
    })? {}
    Ok(hunks)
}

fn parse_hunk_header(header: &str) -> Result<(usize, usize, usize, usize), ResourceError> {
    let ranges = header
        .strip_prefix("@@ -")
        .and_then(|rest| rest.split_once(" @@"))
        .ok_or(ResourceError::Invalid)?
        .0;
    let (old, new) = ranges.split_once(" +").ok_or(ResourceError::Invalid)?;
    let (old_start, old_count) = parse_hunk_range(old)?;
    let (new_start, new_count) = parse_hunk_range(new)?;
    Ok((old_start, old_count, new_start, new_count))
}

fn parse_hunk_range(range: &str) -> Result<(usize, usize), ResourceError> {
    let (start, count) = match range.split_once(',') {
        Some((start, count)) => (start, count),
        None => (range, "1"),
    };
    let start = start.parse::<usize>().map_err(|_| ResourceError::Invalid)?;
    let count = count.parse::<usize>().map_err(|_| ResourceError::Invalid)?;
    if (count > 0 && start == 0) || count > MAX_TRAVERSAL_ENTRIES {
        return Err(ResourceError::Invalid);
    }
    Ok((start, count))
}

#[cfg(unix)]
fn set_executable(file: &std::fs::File, executable: bool) -> std::io::Result<()> {
    use std::os::unix::fs::PermissionsExt;
    let mut permissions = file.metadata()?.permissions();
    let mode = permissions.mode();
    permissions.set_mode(if executable {
        mode | 0o100
    } else {
        mode & !0o111
    });
    file.set_permissions(permissions)
}

#[cfg(not(unix))]
fn set_executable(_file: &std::fs::File, executable: bool) -> std::io::Result<()> {
    if executable {
        Err(std::io::Error::new(
            std::io::ErrorKind::Unsupported,
            "executable bits unsupported",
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

pub(crate) fn map_path_error(error: PathError) -> ResourceError {
    match error {
        PathError::Invalid => ResourceError::Invalid,
        PathError::Denied | PathError::NotRegular => ResourceError::Denied,
        PathError::NotFound => ResourceError::NotFound,
        PathError::AlreadyExists => ResourceError::Conflict,
        PathError::Quota => ResourceError::Limit,
        PathError::Unsupported => ResourceError::Unsupported,
        PathError::UnknownOutcome => ResourceError::UnknownOutcome,
        PathError::Io => ResourceError::Io,
        PathError::Internal => ResourceError::Internal,
    }
}

#[cfg(test)]
mod tests {
    use std::{
        fs,
        io::{BufReader, Cursor},
        path::PathBuf,
        time::Duration,
    };

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    use sha2::{Digest, Sha256};
    #[cfg(any(target_os = "linux", target_os = "macos"))]
    use std::io::Write;

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    use crate::eip::{FileCopyParams, FileMkdirParams, FileMoveParams, FilePatchTextParams};
    use crate::{
        config::Config,
        eip::{
            EIPCallContext, EIPPath, FileFindParams, FileKind, FileListParams, FileReadTextParams,
            FileRemoveParams, FileSearchParams, FileStatParams, FileWriteMode, FileWriteTextParams,
            SearchMode,
        },
        filesystem::DeviceFilesystem,
        operation::{OperationLedger, random_selector},
    };

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    use super::commit_candidate;
    use super::{
        ContentMatcher, PathMatcher, ResourceError, ResourceRegistry, apply_unified_diff,
        join_logical, read_bounded_search_line,
    };

    struct TempTree(PathBuf);

    impl TempTree {
        fn new() -> Self {
            let path = std::env::temp_dir().join(
                random_selector("a13n-envd-resource-test").expect("random temporary directory"),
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

    #[test]
    fn search_pattern_conformance() {
        let cases: serde_json::Value =
            serde_json::from_str(include_str!("../tests/file-patterns.json")).unwrap();
        for case in cases["glob"].as_array().unwrap() {
            let pattern = case["pattern"].as_str().unwrap();
            let matcher = PathMatcher::new(pattern, "pattern").unwrap();
            for path in case["matches"].as_array().unwrap() {
                assert!(matcher.matches(path.as_str().unwrap()), "{pattern}: {path}");
            }
            for path in case["misses"].as_array().unwrap() {
                assert!(
                    !matcher.matches(path.as_str().unwrap()),
                    "{pattern}: {path}"
                );
            }
        }
        for pattern in cases["invalid_glob"].as_array().unwrap() {
            assert!(
                matches!(
                    PathMatcher::new(pattern.as_str().unwrap(), "include_pattern"),
                    Err(ResourceError::InvalidInput {
                        field: "include_pattern",
                        reason: "invalid_glob"
                    })
                ),
                "{pattern}"
            );
        }
        for case in cases["content"].as_array().unwrap() {
            let matcher = ContentMatcher::new(
                if case["regex"].as_bool().unwrap() {
                    SearchMode::Regex
                } else {
                    SearchMode::Literal
                },
                case["pattern"].as_str().unwrap(),
                case["case_sensitive"].as_bool().unwrap(),
            )
            .unwrap();
            assert_eq!(
                matcher.matches(case["text"].as_str().unwrap()),
                case["matches"].as_bool().unwrap(),
                "{case}"
            );
        }
        for pattern in ["(", "(?=a)", r"(a)\1"] {
            assert!(matches!(
                ContentMatcher::new(SearchMode::Regex, pattern, true),
                Err(ResourceError::InvalidInput {
                    field: "query",
                    reason: "invalid_regex"
                })
            ));
        }
    }

    struct Fixture {
        _tree: TempTree,
        native: PathBuf,
        filesystem: std::sync::Arc<DeviceFilesystem>,
        resources: ResourceRegistry,
    }

    impl Fixture {
        #[cfg(any(target_os = "linux", target_os = "macos"))]
        fn new() -> Self {
            Self::with_staging_limits(64 * 1024 * 1024, 64)
        }

        fn read_only() -> Self {
            Self::with_staging_limits(64 * 1024 * 1024, 64)
        }

        fn with_staging_limits(max_bytes: u64, max_objects: u64) -> Self {
            let tree = TempTree::new();
            let native = tree.child("native");
            fs::create_dir(&native).expect("native root");
            let mut config = Config::for_test("env-resource-test");
            config.limits.max_staged_file_bytes = max_bytes;
            config.limits.max_staged_file_objects = max_objects;
            config.limits.max_file_bytes = 1024 * 1024;
            let operations = OperationLedger::new(
                config.device_id.clone(),
                7,
                "session-test".to_owned(),
                256,
                Duration::from_secs(60),
                Duration::from_secs(60),
                std::sync::Arc::new(tokio::sync::Semaphore::new(4096)),
            );
            let filesystem = DeviceFilesystem::new(&config)
                .expect("filesystem")
                .for_session();
            let resources = ResourceRegistry::new(&config, operations);
            Self {
                _tree: tree,
                native,
                filesystem,
                resources,
            }
        }
    }

    fn context(operation_id: &str) -> EIPCallContext {
        EIPCallContext {
            operation_id: operation_id.to_owned(),
            timeout_ms: None,
        }
    }

    impl Fixture {
        fn path(&self, value: &str) -> EIPPath {
            EIPPath {
                path: crate::device_path::from_native(&if value == "/" {
                    self.native.clone()
                } else {
                    self.native.join(value.trim_start_matches('/'))
                })
                .unwrap(),
            }
        }
    }

    #[test]
    fn search_charges_nonempty_context_framing_before_retaining_each_item() {
        let path = EIPPath {
            path: "/search.txt".into(),
        };
        let text = "found \"it\"";
        let preview = text.to_owned();
        let lines = std::collections::VecDeque::from([super::SearchLine {
            number: 1,
            escaped_bytes: super::json_size(&preview).unwrap() - 2,
            text: preview.clone(),
            terminated: true,
            truncated: false,
        }]);
        let item_bytes = super::json_size(&super::FileSearchMatch {
            path: path.clone(),
            line_number: 1,
            preview,
            preview_truncated: false,
            context: format!("{text}\n"),
            context_start_line: 1,
        })
        .unwrap();
        for (budget, retained) in [
            (item_bytes - 1, 0),
            (item_bytes, 1),
            (2 * item_bytes, 1),
            (2 * item_bytes + 1, 2),
        ] {
            let mut page = super::SearchPage {
                matches: Vec::new(),
                matched: 0,
                encoded_bytes: 0,
                byte_limited: false,
                offset: 0,
                max_results: 2,
                max_bytes: budget,
            };
            page.push(&path, 1, 0, &lines).unwrap();
            page.push(&path, 1, 0, &lines).unwrap();
            assert_eq!(page.matches.len(), retained);
            assert_eq!(
                page.encoded_bytes,
                item_bytes * retained as u64 + u64::from(retained == 2)
            );
            assert_eq!(page.byte_limited, retained < 2);
        }
    }

    #[test]
    fn search_many_short_matches_fit_the_response_budget() {
        let fixture = Fixture::read_only();
        fs::write(fixture.native.join("short.txt"), "x\n".repeat(8_000)).unwrap();
        let budget = 512 * 1024;
        let result = fixture
            .resources
            .with_page_response_budget(Some(budget))
            .search(
                &fixture.filesystem,
                &FileSearchParams {
                    context: context("many-matches"),
                    root: fixture.path("/short.txt"),
                    query: "x".to_owned(),
                    mode: SearchMode::Literal,
                    case_sensitive: true,
                    offset: 0,
                    max_results: 8_000,
                    include_hidden: false,
                    max_line_length: 32,
                    include_pattern: "**/*.txt".to_owned(),
                    respect_git_ignore: false,
                    context_lines: 0,
                    max_matches_per_file: None,
                    max_files: Some(1),
                    max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
                },
            )
            .unwrap();
        assert!(result.has_more);
        assert!(result.matches.len() > 1_100);
        let response = serde_json::json!({
            "jsonrpc": "2.0", "id": 1, "eip_session": "ses-test", "result": result
        });
        let size = super::json_size(&response).unwrap();
        assert!(size <= budget, "response uses {size} bytes of {budget}");
    }

    #[test]
    fn search_file_ceiling_returns_a_truncated_page_in_path_order() {
        let fixture = Fixture::read_only();
        fs::create_dir(fixture.native.join("a")).unwrap();
        fs::write(fixture.native.join("a/child.txt"), "needle\n").unwrap();
        fs::write(fixture.native.join("a.txt"), "needle\n").unwrap();
        let params = FileSearchParams {
            context: context("file-ceiling"),
            root: fixture.path("/"),
            query: "needle".to_owned(),
            mode: SearchMode::Regex,
            case_sensitive: true,
            offset: 0,
            max_results: 2,
            include_hidden: false,
            max_line_length: 2_000,
            include_pattern: "**/*.txt".to_owned(),
            respect_git_ignore: false,
            context_lines: 0,
            max_matches_per_file: Some(1),
            max_files: Some(1),
            max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
        };
        let first = fixture
            .resources
            .search(&fixture.filesystem, &params)
            .unwrap();
        assert_eq!(first.matches.len(), 1);
        assert_eq!(first.matches[0].path, fixture.path("/a.txt"));
        assert!(!first.has_more);
    }

    #[test]
    fn single_file_search_preserves_filters_paging_and_explicit_selection() {
        let fixture = Fixture::read_only();
        fs::create_dir(fixture.native.join("ignored")).unwrap();
        fs::write(fixture.native.join(".gitignore"), "ignored/\n").unwrap();
        fs::write(
            fixture.native.join("ignored/.Makefile"),
            "before\nharness-ui\nafter\ntest:\n",
        )
        .unwrap();
        fs::write(fixture.native.join("other"), "harness-ui\n").unwrap();
        let mut params = FileSearchParams {
            context: context("single-file"),
            root: fixture.path("/ignored/.Makefile"),
            query: "harness-ui|^test".to_owned(),
            mode: SearchMode::Regex,
            case_sensitive: true,
            offset: 0,
            max_results: 1,
            include_hidden: false,
            max_line_length: 2_000,
            include_pattern: "/.Makefile".to_owned(),
            respect_git_ignore: true,
            context_lines: 1,
            max_matches_per_file: None,
            max_files: Some(1),
            max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
        };
        let first = fixture
            .resources
            .search(&fixture.filesystem, &params)
            .unwrap();
        assert_eq!(first.matches.len(), 1);
        assert_eq!(first.matches[0].path, params.root);
        assert_eq!(first.matches[0].line_number, 2);
        assert_eq!(first.matches[0].context, "before\nharness-ui\nafter\n");
        assert!(first.has_more);
        params.offset = 1;
        let second = fixture
            .resources
            .search(&fixture.filesystem, &params)
            .unwrap();
        assert_eq!(second.matches[0].line_number, 4);
        assert!(!second.has_more);
        params.offset = 2;
        assert!(
            fixture
                .resources
                .search(&fixture.filesystem, &params)
                .unwrap()
                .matches
                .is_empty()
        );
        params.offset = 0;
        params.include_pattern = "*.py".to_owned();
        assert!(
            fixture
                .resources
                .search(&fixture.filesystem, &params)
                .unwrap()
                .matches
                .is_empty()
        );
        params.include_pattern = "**/*".to_owned();
        params.max_file_bytes = 1;
        assert!(
            fixture
                .resources
                .search(&fixture.filesystem, &params)
                .unwrap()
                .matches
                .is_empty()
        );
        params.max_file_bytes = super::MAX_SEARCH_BYTES_PER_FILE;
        // A full page and per-file cap must not hide invalid data later in a file.
        params.max_matches_per_file = Some(1);
        params.context_lines = 0;
        for (name, bytes) in [
            ("binary", b"harness-ui\n\0".as_slice()),
            ("invalid", b"harness-ui\n\xff".as_slice()),
        ] {
            fs::write(fixture.native.join(name), bytes).unwrap();
            params.root = fixture.path(&format!("/{name}"));
            assert!(
                fixture
                    .resources
                    .search(&fixture.filesystem, &params)
                    .unwrap()
                    .matches
                    .is_empty()
            );
        }
        params.root = fixture.path("/missing");
        assert_eq!(
            fixture.resources.search(&fixture.filesystem, &params),
            Err(ResourceError::NotFound)
        );

        #[cfg(unix)]
        {
            std::os::unix::fs::symlink("ignored/.Makefile", fixture.native.join("alias")).unwrap();
            params.root = fixture.path("/alias");
            let linked = fixture
                .resources
                .search(&fixture.filesystem, &params)
                .unwrap();
            assert_eq!(linked.matches[0].path, fixture.path("/alias"));
            let outside = fixture._tree.child("outside-source");
            fs::create_dir(&outside).unwrap();
            fs::write(outside.join("visible.txt"), "harness-ui").unwrap();
            std::os::unix::fs::symlink(&outside, fixture.native.join("outside")).unwrap();
            params.root = fixture.path("/outside");
            let external = fixture
                .resources
                .search(&fixture.filesystem, &params)
                .unwrap();
            assert_eq!(external.matches.len(), 1);
            let pipe =
                std::ffi::CString::new(fixture.native.join("pipe").as_os_str().as_encoded_bytes())
                    .unwrap();
            // SAFETY: pipe is a live NUL-terminated path owned by this test fixture.
            assert_eq!(unsafe { libc::mkfifo(pipe.as_ptr(), 0o600) }, 0);
            std::os::unix::fs::symlink("pipe", fixture.native.join("pipe-alias")).unwrap();
            for root in ["/pipe", "/pipe-alias"] {
                params.root = fixture.path(root);
                assert_eq!(
                    fixture.resources.search(&fixture.filesystem, &params),
                    Err(ResourceError::InvalidInput {
                        field: "root",
                        reason: "not_searchable"
                    })
                );
            }
        }
    }

    #[test]
    fn applies_strict_unified_diff() {
        let cases = [
            (
                "one\ntwo\n",
                "--- a/file\n+++ b/file\n@@ -1,2 +1,2 @@\n one\n-two\n+three\n",
                "one\nthree\n",
            ),
            ("a\rb\n", "@@ -1 +1 @@\n-a\rb\n+x\n", "x\n"),
            ("a\u{2028}b\n", "@@ -1 +1 @@\n-a\u{2028}b\n+x\n", "x\n"),
            (
                "tail",
                "@@ -1 +1 @@\n-tail\n\\ No newline at end of file\n+done\n\\ No newline at end of file",
                "done",
            ),
        ];
        for (source, patch, expected) in cases {
            let (result, hunks) = patch_bytes(source, patch).expect("patch applies");
            assert_eq!(result, expected);
            assert_eq!(hunks, 1);
        }
    }

    #[test]
    fn discovery_json_prefix_accounts_for_escaping_and_utf8() {
        let text = "中\\\"\t\u{0001}\nend";
        for budget in 0..40 {
            let end = super::json_text_prefix_end(text, budget);
            assert!(text.is_char_boundary(end));
            let encoded = serde_json::to_vec(&text[..end]).unwrap();
            assert!(encoded.len() as u64 <= budget + 2);
            if end < text.len() {
                let next = end + text[end..].chars().next().unwrap().len_utf8();
                assert!(serde_json::to_vec(&text[..next]).unwrap().len() as u64 > budget + 2);
            }
        }
    }

    #[test]
    fn joins_device_absolute_paths() {
        assert_eq!(join_logical("/", "a/b"), "/a/b");
        assert_eq!(join_logical("/root", "a"), "/root/a");
        assert_eq!(join_logical("/C:/", "a"), "/C:/a");
        assert_eq!(
            join_logical("/UNC/server/share/", "a"),
            "/UNC/server/share/a"
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn resource_candidates_enforce_and_release_shared_staging_quota() {
        let fixture = Fixture::with_staging_limits(8, 1);
        let oversized = fixture.resources.write_text(
            &fixture.filesystem,
            &FileWriteTextParams {
                context: context("oversized-staging-write"),
                path: fixture.path("/oversized.txt"),
                mode: FileWriteMode::Create,
                text: "123456789".to_owned(),
                executable: None,
            },
        );
        assert_eq!(oversized, Err(ResourceError::Limit));
        assert!(!fixture.native.join("oversized.txt").exists());

        let written = fixture
            .resources
            .write_text(
                &fixture.filesystem,
                &FileWriteTextParams {
                    context: context("bounded-staging-write"),
                    path: fixture.path("/bounded.txt"),
                    mode: FileWriteMode::Create,
                    text: "12345678".to_owned(),
                    executable: None,
                },
            )
            .expect("failed candidate deletion returns quota to the shared manager");
        assert_eq!(written.1, 8);
        assert_eq!(
            fs::read_to_string(fixture.native.join("bounded.txt")).expect("bounded destination"),
            "12345678"
        );
    }

    #[test]
    fn bounded_search_line_rejects_before_reading_an_unterminated_overflow() {
        let mut reader = BufReader::new(Cursor::new(b"123456789"));
        assert_eq!(
            read_bounded_search_line(&mut reader, 8),
            Err(ResourceError::Limit)
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn candidate_readback_honors_interruption_before_publication() {
        let fixture = Fixture::new();
        let mount = &fixture.filesystem;
        let destination = fixture.path("/verified.bin");
        let expected = vec![42; 64 * 1024 + 1];
        let digest = format!("{:x}", Sha256::digest(&expected));
        // Check before verification, each of two chunks, EOF, then publication.
        for stop in [3, 5] {
            let mut candidate = mount.create_candidate(&destination).unwrap();
            candidate.reserve_bytes(expected.len() as u64).unwrap();
            candidate.file.write_all(&expected).unwrap();
            let mut checks = 0;
            let result = commit_candidate(
                mount,
                &destination,
                FileWriteMode::Create,
                &mut candidate,
                expected.len() as u64,
                &digest,
                || {
                    checks += 1;
                    if checks == stop {
                        Err(ResourceError::Cancelled)
                    } else {
                        Ok(())
                    }
                },
            );
            assert_eq!(result, Err(ResourceError::Cancelled));
            drop(candidate);
            assert_eq!(fs::read_dir(&fixture.native).unwrap().count(), 0);
        }
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn readback_stops_after_one_growth_probe() {
        use std::io::Seek;
        let fixture = Fixture::new();
        let destination = fixture.path("/growing.bin");
        let mut candidate = fixture.filesystem.create_candidate(&destination).unwrap();
        candidate.reserve_bytes(1).unwrap();
        candidate.file.write_all(b"x").unwrap();
        let mut writer = candidate.file.try_clone().unwrap();
        let result = commit_candidate(
            &fixture.filesystem,
            &destination,
            FileWriteMode::Create,
            &mut candidate,
            1,
            &format!("{:x}", Sha256::digest(b"x")),
            || {
                if writer.stream_position().unwrap() == 0 {
                    writer.set_len(1024 * 1024).unwrap();
                }
                Ok(())
            },
        );
        assert_eq!(result, Err(ResourceError::Conflict));
        assert_eq!(writer.stream_position().unwrap(), 2);
        assert!(!fixture.native.join("growing.bin").exists());
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn candidate_path_substitution_cannot_publish_unverified_content() {
        let fixture = Fixture::new();
        let mount = fixture.filesystem.clone();
        let destination = fixture.path("/verified.bin");
        let expected = b"verified";
        let mut candidate = mount
            .create_candidate(&destination)
            .expect("create candidate");
        candidate
            .reserve_bytes(expected.len() as u64)
            .expect("reserve candidate bytes");
        candidate
            .file
            .write_all(expected)
            .expect("write verified candidate");
        let candidate_path = fixture.native.join(&candidate.name);
        let displaced_path = fixture.native.join("displaced-candidate");
        fs::rename(&candidate_path, &displaced_path).expect("displace verified candidate name");
        fs::write(&candidate_path, b"substituted").expect("substitute staging pathname");

        assert_eq!(
            commit_candidate(
                &mount,
                &destination,
                FileWriteMode::Create,
                &mut candidate,
                expected.len() as u64,
                &format!("{:x}", Sha256::digest(expected)),
                || Ok(()),
            ),
            Err(ResourceError::Denied)
        );
        assert!(!fixture.native.join("verified.bin").exists());
        drop(candidate);
        assert_eq!(fs::read(&candidate_path).unwrap(), b"substituted");

        fs::remove_file(candidate_path).expect("remove substituted name");
        fs::remove_file(displaced_path).expect("remove displaced candidate");
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn publication_respects_create_and_upsert_during_external_writes() {
        let fixture = Fixture::new();
        let mount = fixture.filesystem.clone();

        let upsert_path = fixture.path("/upsert.bin");
        let upsert_bytes = b"envd-upsert";
        let mut upsert = mount
            .create_candidate(&upsert_path)
            .expect("create upsert candidate");
        upsert
            .reserve_bytes(upsert_bytes.len() as u64)
            .expect("reserve upsert bytes");
        upsert
            .file
            .write_all(upsert_bytes)
            .expect("write upsert candidate");
        fs::write(fixture.native.join("upsert.bin"), b"external").expect("external create");
        commit_candidate(
            &mount,
            &upsert_path,
            FileWriteMode::Upsert,
            &mut upsert,
            upsert_bytes.len() as u64,
            &format!("{:x}", Sha256::digest(upsert_bytes)),
            || Ok(()),
        )
        .expect("upsert replaces the currently observed regular file");
        assert_eq!(
            fs::read(fixture.native.join("upsert.bin")).unwrap(),
            upsert_bytes
        );

        let create_path = fixture.path("/create.bin");
        let create_bytes = b"envd-create";
        let mut create = mount
            .create_candidate(&create_path)
            .expect("create no-replace candidate");
        create
            .reserve_bytes(create_bytes.len() as u64)
            .expect("reserve create bytes");
        create
            .file
            .write_all(create_bytes)
            .expect("write create candidate");
        fs::write(fixture.native.join("create.bin"), b"external").expect("external wins create");
        assert_eq!(
            commit_candidate(
                &mount,
                &create_path,
                FileWriteMode::Create,
                &mut create,
                create_bytes.len() as u64,
                &format!("{:x}", Sha256::digest(create_bytes)),
                || Ok(()),
            ),
            Err(ResourceError::Conflict)
        );
        assert_eq!(
            fs::read(fixture.native.join("create.bin")).unwrap(),
            b"external"
        );
    }

    #[test]
    fn observes_text_and_structured_resources_with_explicit_offsets() {
        let fixture = Fixture::read_only();
        fs::create_dir(fixture.native.join("docs")).expect("docs directory");
        fs::create_dir_all(fixture.native.join("nested/child")).expect("nested directories");
        fs::write(fixture.native.join("docs/main.txt"), "alpha\nbeta\n").expect("text fixture");
        fs::write(
            fixture.native.join("docs/invalid-after-page.bin"),
            b"valid\n\xff",
        )
        .expect("invalid trailing text fixture");
        fs::write(
            fixture.native.join("docs/boundaries.txt"),
            "a\rb\nc\u{2028}d\r\ne",
        )
        .expect("line boundary fixture");
        for index in 0..8 {
            fs::write(
                fixture.native.join(format!("docs/item-{index}.txt")),
                format!("needle {index}\n"),
            )
            .expect("search fixture");
        }

        let stat = fixture
            .resources
            .stat(
                &fixture.filesystem,
                &FileStatParams {
                    context: context("stat"),
                    path: fixture.path("/docs/main.txt"),
                    follow_symlinks: true,
                },
            )
            .expect("stat succeeds");
        assert_eq!(stat.info.kind, FileKind::File);

        let first = fixture
            .resources
            .read_text(
                &fixture.filesystem,
                &FileReadTextParams {
                    context: context("text-1"),
                    text_byte_limit: None,
                    path: fixture.path("/docs/main.txt"),
                    line_offset: 0,
                    line_limit: 1,
                    max_line_length: 2_000,
                },
            )
            .expect("first text segment");
        assert_eq!(first.text, "alpha\n");
        assert_eq!(first.lines_read, 1);
        assert!(first.has_more);
        let second = fixture
            .resources
            .read_text(
                &fixture.filesystem,
                &FileReadTextParams {
                    context: context("text-2"),
                    text_byte_limit: None,
                    path: fixture.path("/docs/main.txt"),
                    line_offset: first.line_offset + first.lines_read,
                    line_limit: 1,
                    max_line_length: 2_000,
                },
            )
            .expect("second text segment");
        assert_eq!(second.text, "beta\n");
        assert_eq!(second.lines_read, 1);
        assert!(!second.has_more);

        let valid_page = fixture
            .resources
            .read_text(
                &fixture.filesystem,
                &FileReadTextParams {
                    context: context("text-invalid-after-page"),
                    text_byte_limit: None,
                    path: fixture.path("/docs/invalid-after-page.bin"),
                    line_offset: 0,
                    line_limit: 1,
                    max_line_length: 2_000,
                },
            )
            .expect("invalid UTF-8 after the requested page is not scanned");
        assert_eq!(valid_page.text, "valid\n");
        assert_eq!(valid_page.lines_read, 1);
        assert!(valid_page.has_more);

        let boundaries = fixture
            .resources
            .read_text(
                &fixture.filesystem,
                &FileReadTextParams {
                    context: context("text-boundaries"),
                    text_byte_limit: None,
                    path: fixture.path("/docs/boundaries.txt"),
                    line_offset: 1,
                    line_limit: 1,
                    max_line_length: 2_000,
                },
            )
            .expect("LF-only line selection succeeds");
        assert_eq!(boundaries.text, "c\u{2028}d\r\n");
        assert_eq!(boundaries.lines_read, 1);
        assert!(boundaries.has_more);

        let first_list = fixture
            .resources
            .list(
                &fixture.filesystem,
                &FileListParams {
                    context: context("list-1"),
                    path: fixture.path("/docs"),
                    offset: 0,
                    max_results: 3,
                    include_hidden: false,
                },
            )
            .expect("first list segment");
        assert_eq!(first_list.entries.len(), 3);
        assert!(first_list.has_more);
        let continued = fixture
            .resources
            .list(
                &fixture.filesystem,
                &FileListParams {
                    context: context("list-2"),
                    path: fixture.path("/docs"),
                    offset: first_list.offset + first_list.entries.len() as u64,
                    max_results: 3,
                    include_hidden: false,
                },
            )
            .expect("list continuation");
        assert_eq!(continued.entries.len(), 3);
        assert!(continued.has_more);
        assert_ne!(continued.entries, first_list.entries);

        let found = fixture
            .resources
            .find(
                &fixture.filesystem,
                &FileFindParams {
                    context: context("find"),
                    root: fixture.path("/"),
                    pattern: "*.txt".to_owned(),
                    offset: 0,
                    max_results: 100,
                    recursive: true,
                    include_hidden: false,
                    kinds: vec![FileKind::File],
                    respect_git_ignore: false,
                },
            )
            .expect("find succeeds");
        assert_eq!(found.entries.len(), 10);
        assert!(!found.has_more);

        let searched = fixture
            .resources
            .search(
                &fixture.filesystem,
                &FileSearchParams {
                    context: context("search"),
                    root: fixture.path("/docs"),
                    query: "needle".to_owned(),
                    mode: SearchMode::Literal,
                    case_sensitive: true,
                    offset: 0,
                    max_results: 100,
                    include_hidden: false,
                    max_line_length: 2_000,
                    include_pattern: "**/*".to_owned(),
                    respect_git_ignore: false,
                    context_lines: 0,
                    max_matches_per_file: None,
                    max_files: None,
                    max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
                },
            )
            .expect("search succeeds");
        assert_eq!(searched.matches.len(), 8);
        assert!(!searched.has_more);
        assert!(
            searched
                .matches
                .windows(2)
                .all(|pair| pair[0].path.path <= pair[1].path.path)
        );

        let boundary_search = fixture
            .resources
            .search(
                &fixture.filesystem,
                &FileSearchParams {
                    context: context("search-boundaries"),
                    root: fixture.path("/docs"),
                    query: "d".to_owned(),
                    mode: SearchMode::Literal,
                    case_sensitive: true,
                    offset: 0,
                    max_results: 10,
                    include_hidden: false,
                    max_line_length: 2_000,
                    include_pattern: "**/*".to_owned(),
                    respect_git_ignore: false,
                    context_lines: 0,
                    max_matches_per_file: None,
                    max_files: None,
                    max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
                },
            )
            .expect("LF-only search succeeds");
        let boundary_match = boundary_search
            .matches
            .iter()
            .find(|matched| matched.path == fixture.path("/docs/boundaries.txt"))
            .expect("boundary file match");
        assert_eq!(boundary_match.line_number, 2);
        assert_eq!(boundary_match.preview, "c\u{2028}d\r");
    }

    #[test]
    fn exact_text_budget_probes_eof_without_decoding_the_next_line() {
        let fixture = Fixture::read_only();
        let params = FileReadTextParams {
            context: context("exact-page"),
            path: fixture.path("/page"),
            line_offset: 0,
            line_limit: 2,
            max_line_length: 100,
            text_byte_limit: Some(2),
        };
        for (bytes, has_more) in [(b"a\n\xff".as_slice(), true), (b"a\n", false)] {
            fs::write(fixture.native.join("page"), bytes).unwrap();
            let page = fixture
                .resources
                .read_text(&fixture.filesystem, &params)
                .unwrap();
            assert_eq!(page.text, "a\n");
            assert_eq!(page.has_more, has_more);
        }
    }

    #[test]
    fn text_byte_limit_preserves_line_continuation_and_provider_ceiling() {
        let fixture = Fixture::read_only();
        fs::write(fixture.native.join("text.txt"), "中文\r\n中文\r\ntail").expect("text fixture");
        let mut params = FileReadTextParams {
            context: context("bounded-read"),
            path: fixture.path("/text.txt"),
            line_offset: 0,
            line_limit: 1000,
            max_line_length: 1000,
            text_byte_limit: Some(8),
        };
        let first = fixture
            .resources
            .read_text(&fixture.filesystem, &params)
            .unwrap();
        assert_eq!(first.text, "中文\r\n");
        assert_eq!(first.lines_read, 1);
        assert!(first.has_more);
        assert!(first.truncated_lines.is_empty());
        params.line_offset += first.lines_read;
        let second = fixture
            .resources
            .read_text(&fixture.filesystem, &params)
            .unwrap();
        assert_eq!(second.text, "中文\r\n");
        assert_eq!(second.lines_read, 1);
        params.line_offset += second.lines_read;
        let last = fixture
            .resources
            .read_text(&fixture.filesystem, &params)
            .unwrap();
        assert_eq!(last.text, "tail");
        assert!(!last.has_more);
        params.line_offset = 3;
        let end = fixture
            .resources
            .read_text(&fixture.filesystem, &params)
            .unwrap();
        assert!(end.text.is_empty());
        assert_eq!(end.lines_read, 0);
        assert!(!end.has_more);
        params.line_offset = 0;
        params.text_byte_limit = Some(1);
        assert!(matches!(
            fixture.resources.read_text(&fixture.filesystem, &params),
            Err(super::ResourceError::OutputLimit)
        ));
        params.text_byte_limit = Some(0);
        assert!(matches!(
            fixture.resources.read_text(&fixture.filesystem, &params),
            Err(super::ResourceError::Limit)
        ));
        let provider_limit = fixture.resources.inner.max_inline_bytes;
        fs::write(
            fixture.native.join("text.txt"),
            "abcd\n".repeat((provider_limit / 5 + 2) as usize),
        )
        .unwrap();
        params.line_limit = u64::MAX;
        params.text_byte_limit = Some(u64::MAX);
        let bounded = fixture
            .resources
            .read_text(&fixture.filesystem, &params)
            .unwrap();
        assert_eq!(bounded.text.len() as u64, provider_limit / 5 * 5);
        assert!(bounded.has_more);
    }

    #[test]
    fn reads_and_searches_files_larger_than_the_mutation_limit() {
        let fixture = Fixture::read_only();
        let mut content = b"needle at the start".to_vec();
        content.resize(2 * 1024 * 1024, b'x');
        fs::write(fixture.native.join("large.txt"), content).expect("large source fixture");

        let read = fixture
            .resources
            .read_text(
                &fixture.filesystem,
                &FileReadTextParams {
                    context: context("large-read"),
                    text_byte_limit: None,
                    path: fixture.path("/large.txt"),
                    line_offset: 0,
                    line_limit: 1,
                    max_line_length: 32,
                },
            )
            .expect("large source remains readable through a bounded text page");
        assert_eq!(read.lines_read, 1);
        assert!(read.text.starts_with("needle at the start"));
        assert_eq!(read.truncated_lines, vec![1]);

        let searched = fixture
            .resources
            .search(
                &fixture.filesystem,
                &FileSearchParams {
                    context: context("large-search"),
                    root: fixture.path("/"),
                    query: "needle".to_owned(),
                    mode: SearchMode::Literal,
                    case_sensitive: true,
                    offset: 0,
                    max_results: 10,
                    include_hidden: false,
                    max_line_length: 32,
                    include_pattern: "**/*".to_owned(),
                    respect_git_ignore: false,
                    context_lines: 0,
                    max_matches_per_file: None,
                    max_files: None,
                    max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
                },
            )
            .expect("search uses its own scan ceiling");
        assert_eq!(searched.matches.len(), 1);
        assert_eq!(searched.matches[0].path, fixture.path("/large.txt"));
    }

    #[test]
    fn traversal_prunes_hidden_directories_and_pages_by_global_path_order() {
        let fixture = Fixture::read_only();
        fs::create_dir_all(fixture.native.join("a")).expect("ordered directory");
        fs::write(fixture.native.join("a/x.txt"), "visible").expect("nested file");
        fs::write(fixture.native.join("a-b.txt"), "visible").expect("sibling file");
        fs::create_dir(fixture.native.join(".hidden")).expect("hidden directory");
        let hidden = fs::File::create(fixture.native.join(".hidden/oversized.txt"))
            .expect("hidden sparse source");
        hidden
            .set_len(super::MAX_SEARCH_BYTES_PER_FILE + 1)
            .expect("extends hidden sparse source");

        let found = fixture
            .resources
            .find(
                &fixture.filesystem,
                &FileFindParams {
                    context: context("ordered-find"),
                    root: fixture.path("/"),
                    pattern: "*.txt".to_owned(),
                    offset: 0,
                    max_results: 2,
                    recursive: true,
                    include_hidden: false,
                    kinds: vec![FileKind::File],
                    respect_git_ignore: false,
                },
            )
            .expect("find prunes hidden directories");
        assert_eq!(
            found
                .entries
                .iter()
                .map(|entry| entry.relative_path.as_str())
                .collect::<Vec<_>>(),
            vec!["a-b.txt", "a/x.txt"]
        );

        let searched = fixture
            .resources
            .search(
                &fixture.filesystem,
                &FileSearchParams {
                    context: context("hidden-search"),
                    root: fixture.path("/"),
                    query: "absent".to_owned(),
                    mode: SearchMode::Literal,
                    case_sensitive: true,
                    offset: 0,
                    max_results: 10,
                    include_hidden: false,
                    max_line_length: 32,
                    include_pattern: "**/*".to_owned(),
                    respect_git_ignore: false,
                    context_lines: 0,
                    max_matches_per_file: None,
                    max_files: None,
                    max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
                },
            )
            .expect("search never scans the hidden sparse source");
        assert!(searched.matches.is_empty());
    }

    #[test]
    fn invalid_gitignore_lines_preserve_valid_rules_in_find_and_search() {
        let fixture = Fixture::read_only();
        fs::create_dir_all(fixture.native.join("src")).unwrap();
        fs::create_dir_all(fixture.native.join("ignored")).unwrap();
        fs::write(
            fixture.native.join(".gitignore"),
            "ignored/\ntrailing\\\n*.tmp\n[z-a]\n",
        )
        .unwrap();
        fs::write(
            fixture.native.join("src/.gitignore"),
            "*.log\ntrailing\\\n!keep.tmp\n[z-a]\n",
        )
        .unwrap();
        for path in [
            "ignored/a.py",
            "src/a.py",
            "src/b.tmp",
            "src/keep.tmp",
            "src/skip.log",
        ] {
            fs::write(fixture.native.join(path), "needle\n").unwrap();
        }
        for respect_git_ignore in [true, false] {
            let expected = if respect_git_ignore {
                vec!["src/a.py", "src/keep.tmp"]
            } else {
                vec![
                    "ignored/a.py",
                    "src/a.py",
                    "src/b.tmp",
                    "src/keep.tmp",
                    "src/skip.log",
                ]
            };
            let found = fixture
                .resources
                .find(
                    &fixture.filesystem,
                    &FileFindParams {
                        context: context("invalid-gitignore-find"),
                        root: fixture.path("/"),
                        pattern: "**/*".to_owned(),
                        offset: 0,
                        max_results: 10,
                        recursive: true,
                        include_hidden: false,
                        kinds: vec![FileKind::File],
                        respect_git_ignore,
                    },
                )
                .expect("invalid ignore lines do not fail find");
            assert_eq!(
                found
                    .entries
                    .iter()
                    .map(|entry| entry.relative_path.as_str())
                    .collect::<Vec<_>>(),
                expected,
            );
            let searched = fixture
                .resources
                .search(
                    &fixture.filesystem,
                    &FileSearchParams {
                        context: context("invalid-gitignore-search"),
                        root: fixture.path("/"),
                        query: "needle".to_owned(),
                        mode: SearchMode::Literal,
                        case_sensitive: true,
                        offset: 0,
                        max_results: 10,
                        include_hidden: false,
                        max_line_length: 32,
                        include_pattern: "**/*".to_owned(),
                        respect_git_ignore,
                        context_lines: 0,
                        max_matches_per_file: None,
                        max_files: None,
                        max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
                    },
                )
                .expect("invalid ignore lines do not fail search");
            assert_eq!(
                searched
                    .matches
                    .iter()
                    .map(|entry| entry.path.clone())
                    .collect::<Vec<_>>(),
                expected
                    .iter()
                    .map(|path| fixture.path(&format!("/{path}")))
                    .collect::<Vec<_>>(),
            );
            assert!(!found.has_more && !searched.has_more);
        }
    }

    #[test]
    fn find_and_search_apply_gitignore_include_context_and_limits_in_resource_worker() {
        let fixture = Fixture::read_only();
        fs::create_dir_all(fixture.native.join("src")).expect("source directory");
        fs::create_dir_all(fixture.native.join("ignored")).expect("ignored directory");
        fs::write(fixture.native.join(".gitignore"), "ignored/\n").expect("gitignore fixture");
        fs::write(
            fixture.native.join("src/match.py"),
            "before\nneedle one\nafter\nneedle two\n",
        )
        .expect("search fixture");
        fs::write(fixture.native.join("src/other.txt"), "needle\n").expect("excluded fixture");
        fs::write(fixture.native.join("ignored/hidden.py"), "needle\n")
            .expect("ignored search fixture");

        let found = fixture
            .resources
            .find(
                &fixture.filesystem,
                &FileFindParams {
                    context: context("gitignore-find"),
                    root: fixture.path("/"),
                    pattern: "*.py".to_owned(),
                    offset: 0,
                    max_results: 10,
                    recursive: true,
                    include_hidden: false,
                    kinds: vec![FileKind::File],
                    respect_git_ignore: true,
                },
            )
            .expect("gitignore-aware find succeeds");
        assert_eq!(
            found
                .entries
                .iter()
                .map(|entry| entry.relative_path.as_str())
                .collect::<Vec<_>>(),
            vec!["src/match.py"]
        );

        let searched = fixture
            .resources
            .search(
                &fixture.filesystem,
                &FileSearchParams {
                    context: context("filtered-search"),
                    root: fixture.path("/"),
                    query: "needle".to_owned(),
                    mode: SearchMode::Literal,
                    case_sensitive: true,
                    offset: 0,
                    max_results: 10,
                    include_hidden: false,
                    max_line_length: 2_000,
                    include_pattern: "**/*.py".to_owned(),
                    respect_git_ignore: true,
                    context_lines: 1,
                    max_matches_per_file: Some(1),
                    max_files: Some(10),
                    max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
                },
            )
            .expect("bounded filtered search succeeds");
        assert_eq!(searched.matches.len(), 1);
        assert_eq!(searched.matches[0].path, fixture.path("/src/match.py"));
        assert_eq!(searched.matches[0].line_number, 2);
        assert_eq!(searched.matches[0].context, "before\nneedle one\nafter\n");
        assert_eq!(searched.matches[0].context_start_line, 1);
        assert!(!searched.has_more);
    }

    #[cfg(target_os = "linux")]
    #[test]
    fn traversal_omits_unrepresentable_names() {
        use std::os::unix::ffi::OsStringExt;

        let fixture = Fixture::read_only();
        let invalid = std::ffi::OsString::from_vec(vec![b'b', b'a', b'd', 0xff]);
        if let Err(error) = fs::write(fixture.native.join(invalid), "content") {
            if error.raw_os_error() == Some(libc::EILSEQ) {
                return;
            }
            panic!("non-UTF-8 fixture: {error}");
        }
        fs::write(fixture.native.join("valid.txt"), "content").expect("UTF-8 fixture");

        let listed = fixture
            .resources
            .list(
                &fixture.filesystem,
                &FileListParams {
                    context: context("unrepresentable-list"),
                    path: fixture.path("/"),
                    offset: 0,
                    max_results: 10,
                    include_hidden: true,
                },
            )
            .expect("listing omits the non-UTF-8 name");
        assert_eq!(listed.entries.len(), 1);
        assert_eq!(listed.entries[0].relative_path, "valid.txt");
        assert_eq!(listed.omitted_unrepresentable_entries, 1);
    }

    #[cfg(unix)]
    #[test]
    fn absolute_paths_and_symlinks_can_access_outside_the_working_directory() {
        use std::os::unix::fs::symlink;
        let fixture = Fixture::read_only();
        let outside = fixture._tree.child("outside.txt");
        fs::write(&outside, "outside").unwrap();
        symlink(&outside, fixture.native.join("link")).unwrap();
        for path in [
            EIPPath {
                path: crate::device_path::from_native(&outside).unwrap(),
            },
            fixture.path("/link"),
        ] {
            let stat = fixture
                .resources
                .stat(
                    &fixture.filesystem,
                    &FileStatParams {
                        context: context("outside-stat"),
                        path,
                        follow_symlinks: true,
                    },
                )
                .unwrap();
            assert_eq!(stat.info.kind, FileKind::File);
        }
    }

    #[cfg(windows)]
    #[test]
    fn recursively_removes_a_windows_directory_tree() {
        let fixture = Fixture::with_staging_limits(64 * 1024 * 1024, 64);
        fs::create_dir_all(fixture.native.join("tree/first/nested"))
            .expect("first directory branch");
        fs::create_dir_all(fixture.native.join("tree/second")).expect("second directory branch");
        fs::write(fixture.native.join("tree/first/nested/one.txt"), "one").expect("first file");
        fs::write(fixture.native.join("tree/second/two.txt"), "two").expect("second file");

        let removed = fixture
            .resources
            .remove(
                &fixture.filesystem,
                &FileRemoveParams {
                    context: context("recursive-remove"),
                    path: fixture.path("/tree"),
                    expected_kind: FileKind::Directory,
                    recursive: true,
                    max_entries: 6,
                },
            )
            .expect("recursive removal succeeds");

        assert_eq!(removed, 6);
        assert!(!fixture.native.join("tree").exists());
    }

    #[cfg(windows)]
    #[test]
    fn replaces_an_existing_windows_file_without_native_identity() {
        let fixture = Fixture::with_staging_limits(64 * 1024 * 1024, 64);
        fs::write(fixture.native.join("target.txt"), "old").expect("existing target");

        let (info, bytes) = fixture
            .resources
            .write_text(
                &fixture.filesystem,
                &FileWriteTextParams {
                    context: context("replace"),
                    path: fixture.path("/target.txt"),
                    mode: FileWriteMode::Replace,
                    text: "new content".to_owned(),
                    executable: None,
                },
            )
            .expect("replace succeeds");

        assert_eq!(info.path, fixture.path("/target.txt"));
        assert_eq!(bytes, 11);
        assert_eq!(
            fs::read_to_string(fixture.native.join("target.txt")).expect("replaced target"),
            "new content"
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn mkdir_follows_directory_links_only_in_parents() {
        use std::os::unix::fs::symlink;
        let fixture = Fixture::new();
        let root = &fixture.native;
        fs::create_dir_all(root.join("directory/existing_sub")).unwrap();
        fs::write(root.join("file"), "contents").unwrap();
        symlink("directory", root.join("dir_link")).unwrap();
        symlink("missing", root.join("dangling_link")).unwrap();
        symlink("file", root.join("file_link")).unwrap();

        for (path, created_path) in [
            ("/dir_link/new_child", "directory/new_child"),
            (
                "/dir_link/existing_sub/new_child",
                "directory/existing_sub/new_child",
            ),
        ] {
            let (info, created) = fixture
                .resources
                .mkdir(
                    &fixture.filesystem,
                    &FileMkdirParams {
                        context: context("mkdir-child"),
                        path: fixture.path(path),
                        parents: true,
                        exist_ok: false,
                    },
                )
                .unwrap_or_else(|error| panic!("mkdir {path}: {error:?}"));
            assert_eq!(info.kind, FileKind::Directory, "{path}");
            assert_eq!(created, 1, "{path}");
            assert!(root.join(created_path).is_dir(), "{path}");
        }

        for (path, exist_ok) in [
            ("/dir_link", true),
            ("/dangling_link/child", false),
            ("/file_link/child", false),
        ] {
            assert_eq!(
                fixture.resources.mkdir(
                    &fixture.filesystem,
                    &FileMkdirParams {
                        context: context("mkdir-conflict"),
                        path: fixture.path(path),
                        parents: true,
                        exist_ok,
                    }
                ),
                Err(ResourceError::Conflict),
                "{path}"
            );
        }
        assert!(!root.join("missing").exists());
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn ignore_discovery_does_not_follow_links() {
        use std::os::unix::fs::symlink;
        let fixture = Fixture::new();
        let root = &fixture.native;
        fs::write(root.join("rules"), "ignored\n").unwrap();
        let ignore = root.join(".gitignore");
        symlink(root.join("rules"), &ignore).unwrap();
        assert!(
            super::extend_ignore_specs(root, Default::default())
                .unwrap()
                .is_empty()
        );
        fs::remove_file(&ignore).unwrap();
        fs::create_dir(&ignore).unwrap();
        assert!(
            super::extend_ignore_specs(root, Default::default())
                .unwrap()
                .is_empty()
        );
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn mutations_preserve_preconditions_and_publish_complete_candidates() {
        let fixture = Fixture::new();
        fixture
            .resources
            .mkdir(
                &fixture.filesystem,
                &FileMkdirParams {
                    context: context("mkdir"),
                    path: fixture.path("/work/nested"),
                    parents: true,
                    exist_ok: false,
                },
            )
            .expect("mkdir succeeds");
        let (_created, bytes) = fixture
            .resources
            .write_text(
                &fixture.filesystem,
                &FileWriteTextParams {
                    context: context("write"),
                    path: fixture.path("/work/nested/source.txt"),
                    mode: FileWriteMode::Create,
                    text: "hello world\n".to_owned(),
                    executable: Some(false),
                },
            )
            .expect("create succeeds");
        assert_eq!(bytes, 12);
        let (_appended, _) = fixture
            .resources
            .write_text(
                &fixture.filesystem,
                &FileWriteTextParams {
                    context: context("append"),
                    path: fixture.path("/work/nested/source.txt"),
                    mode: FileWriteMode::Append,
                    text: "tail\n".to_owned(),
                    executable: None,
                },
            )
            .expect("append uses atomic replacement");
        fixture
            .resources
            .patch_text(
                &fixture.filesystem,
                &FilePatchTextParams {
                    context: context("patch"),
                    path: fixture.path("/work/nested/source.txt"),
                    patch_format: "unified_diff".to_owned(),
                    patch: "@@ -1,2 +1,2 @@\n-hello world\n+hello block2\n tail\n".to_owned(),
                },
            )
            .expect("patch succeeds");
        assert_eq!(
            fs::read_to_string(fixture.native.join("work/nested/source.txt"))
                .expect("reads patched file"),
            "hello block2\ntail\n"
        );

        fixture
            .resources
            .copy(
                &fixture.filesystem,
                &FileCopyParams {
                    context: context("copy"),
                    source: fixture.path("/work/nested/source.txt"),
                    destination: fixture.path("/work/nested/copy.txt"),
                    replace: false,
                },
            )
            .expect("atomic copy succeeds");
        let moved = fixture
            .resources
            .move_path(
                &fixture.filesystem,
                &FileMoveParams {
                    context: context("move"),
                    source: fixture.path("/work/nested/copy.txt"),
                    destination: fixture.path("/work/moved.txt"),
                    replace: false,
                },
            )
            .expect("atomic move succeeds");
        fixture
            .resources
            .remove(
                &fixture.filesystem,
                &FileRemoveParams {
                    context: context("remove"),
                    path: moved.path,
                    expected_kind: FileKind::File,
                    recursive: false,
                    max_entries: 1,
                },
            )
            .expect("removal succeeds");
        assert!(!fixture.native.join("work/moved.txt").exists());
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn truncates_long_search_previews_and_preflights_recursive_remove() {
        let fixture = Fixture::new();
        fs::write(fixture.native.join("long.txt"), vec![b'a'; 64 * 1024 + 1])
            .expect("long-line fixture");
        let searched = fixture.resources.search(
            &fixture.filesystem,
            &FileSearchParams {
                context: context("long-search"),
                root: fixture.path("/"),
                query: "a".to_owned(),
                mode: SearchMode::Literal,
                case_sensitive: true,
                offset: 0,
                max_results: 100,
                include_hidden: false,
                max_line_length: 2_000,
                include_pattern: "**/*".to_owned(),
                respect_git_ignore: false,
                context_lines: 0,
                max_matches_per_file: None,
                max_files: None,
                max_file_bytes: super::MAX_SEARCH_BYTES_PER_FILE,
            },
        );
        let searched = searched.expect("long search line is readable through a bounded preview");
        assert_eq!(searched.matches.len(), 1);
        assert_eq!(searched.matches[0].preview.len(), 2_000);
        assert!(searched.matches[0].preview_truncated);

        fs::create_dir_all(fixture.native.join("tree/child")).expect("remove tree");
        fs::write(fixture.native.join("tree/child/file"), b"data").expect("remove file");
        let bounded = fixture.resources.remove(
            &fixture.filesystem,
            &FileRemoveParams {
                context: context("remove-bounded"),
                path: fixture.path("/tree"),
                expected_kind: FileKind::Directory,
                recursive: true,
                max_entries: 2,
            },
        );
        assert!(matches!(bounded, Err(ResourceError::Limit)));
        assert!(fixture.native.join("tree/child/file").exists());

        let removed = fixture
            .resources
            .remove(
                &fixture.filesystem,
                &FileRemoveParams {
                    context: context("remove-complete"),
                    path: fixture.path("/tree"),
                    expected_kind: FileKind::Directory,
                    recursive: true,
                    max_entries: 3,
                },
            )
            .expect("bounded recursive remove succeeds");
        assert_eq!(removed, 3);
        assert!(!fixture.native.join("tree").exists());
    }

    fn patch_bytes(source: &str, patch: &str) -> Result<(String, u64), ResourceError> {
        let mut output = Vec::new();
        let hunks = apply_unified_diff(
            BufReader::with_capacity(3, source.as_bytes()),
            patch,
            u64::MAX,
            || Ok(()),
            |bytes| {
                output.extend_from_slice(bytes);
                Ok(())
            },
        )?;
        Ok((String::from_utf8(output).unwrap(), hunks))
    }

    #[test]
    fn validates_patch_counts_and_no_newline_markers() {
        assert!(matches!(
            patch_bytes("one\ntwo\n", "@@ -1,1 +1,1 @@\n one\n-two\n+three\n"),
            Err(ResourceError::Invalid)
        ));
        assert!(matches!(
            patch_bytes("one\ntwo\n", "@@ -2 +9 @@\n-two\n+three\n"),
            Err(ResourceError::Invalid)
        ));
        let patch =
            "@@ -1 +1 @@\n-old\n\\ No newline at end of file\n+new\n\\ No newline at end of file\n";
        let (result, hunks) = patch_bytes("old", patch).expect("no-newline patch applies");
        assert_eq!(result, "new");
        assert_eq!(hunks, 1);
        let patch = patch
            .replace("old\n", "old\r\n")
            .replace("new\n", "new\r\n");
        assert_eq!(patch_bytes("old\r", &patch).unwrap().0, "new\r");
        for invalid in [
            "@@ -1 +1,2 @@\n-old\n+new\n\\ No newline at end of file\n+next\n",
            "@@ -1 +1 @@\n-old\n+new\n\\ No newline at end of file\n",
            "@@ -1 +1 @@\n-old\n+\n\\ No newline at end of file\n",
        ] {
            assert_eq!(
                patch_bytes("old\ntail\n", invalid),
                Err(ResourceError::Invalid)
            );
        }
    }

    #[test]
    fn patch_preserves_split_utf8_and_rejects_non_ascii_tags() {
        let patch = "@@ -2 +2 @@\n-old\n+new\n";
        assert_eq!(
            patch_bytes("xx𐍈é\nold\n💚\n", patch).unwrap(),
            ("xx𐍈é\nnew\n💚\n".into(), 1)
        );
        assert!(matches!(
            patch_bytes("old\n", "@@ -1 +1 @@\néold\n"),
            Err(ResourceError::Invalid)
        ));
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn oversized_streamed_patch_discards_candidate_and_releases_quota() {
        let fixture = Fixture::with_staging_limits(2 * 1024 * 1024, 1);
        let target = fixture.native.join("target.txt");
        let original = "old\n".to_owned() + &"x".repeat(1024 * 1024 - 4);
        fs::write(&target, &original).unwrap();
        let params = FilePatchTextParams {
            context: context("patch-limit"),
            path: fixture.path("/target.txt"),
            patch_format: "unified_diff".to_owned(),
            patch: "@@ -1 +1 @@\n-old\n+longer replacement\n".to_owned(),
        };
        assert!(matches!(
            fixture.resources.patch_text(&fixture.filesystem, &params),
            Err(ResourceError::Limit)
        ));
        assert_eq!(fs::read_to_string(&target).unwrap(), original);
        let _all_quota = fixture.filesystem.reserve_staging(2 * 1024 * 1024).unwrap();
    }

    #[cfg(any(target_os = "linux", target_os = "macos"))]
    #[test]
    fn staged_replacement_refuses_symlink_leaf_but_patch_follows_native_target() {
        use std::os::unix::fs::symlink;

        let fixture = Fixture::new();
        fs::write(fixture.native.join("target.txt"), b"original").expect("target fixture");
        symlink("target.txt", fixture.native.join("link.txt")).expect("symlink fixture");
        let result = fixture.resources.write_text(
            &fixture.filesystem,
            &FileWriteTextParams {
                context: context("symlink-write"),
                path: fixture.path("/link.txt"),
                mode: FileWriteMode::Replace,
                text: "replacement".to_owned(),
                executable: None,
            },
        );
        assert!(matches!(result, Err(ResourceError::Denied)));
        assert_eq!(
            fs::read_to_string(fixture.native.join("target.txt")).expect("target remains"),
            "original"
        );

        let patch = "@@ -1 +1 @@\n-original\n\\ No newline at end of file\n+patched\n\\ No newline at end of file\n";
        let (info, hunks) = fixture
            .resources
            .patch_text(
                &fixture.filesystem,
                &FilePatchTextParams {
                    context: context("symlink-patch"),
                    path: fixture.path("/link.txt"),
                    patch_format: "unified_diff".to_owned(),
                    patch: patch.to_owned(),
                },
            )
            .expect("patches contained symlink target");
        assert_eq!(info.path, fixture.path("/link.txt"));
        assert_eq!(hunks, 1);
        assert!(
            fs::symlink_metadata(fixture.native.join("link.txt"))
                .expect("link remains")
                .file_type()
                .is_symlink()
        );
        assert_eq!(
            fs::read_to_string(fixture.native.join("target.txt")).expect("patched target"),
            "patched"
        );
    }
}

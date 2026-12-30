"""Agent memory: the store contracts, the file format every file store applies, a local directory store, and the Memory Provider definitions for Mem0 and Supermemory."""

from .builtins import BUILT_IN_MEMORY_PROVIDERS
from .contracts import (
    Changes,
    FileEntry,
    FileStore,
    FileText,
    FullResync,
    GrepMatch,
    MemoryAccess,
    MemoryErrorCode,
    MemoryRecord,
    MemoryStoreError,
    Origin,
    RecordPage,
    RecordStore,
    SearchableFileStore,
    validate_record_text,
)
from .definition import MemoryProviderDefinition
from .directory import DirectoryFileStore
from .files import FileFormat, describe, validate_directory, validate_path
from .mem0 import (
    MEM0_OSS,
    MEM0_PLATFORM,
    Mem0Credential,
    Mem0OSSConfiguration,
    Mem0PlatformConfiguration,
)
from .supermemory import SUPERMEMORY, SupermemoryConfiguration, SupermemoryCredential
from .supermemory_options import RecordFilter, RecordMetadata, SupermemoryStore

__all__ = [
    "BUILT_IN_MEMORY_PROVIDERS",
    "MEM0_OSS",
    "MEM0_PLATFORM",
    "SUPERMEMORY",
    "Changes",
    "DirectoryFileStore",
    "FileEntry",
    "FileFormat",
    "FileStore",
    "FileText",
    "FullResync",
    "GrepMatch",
    "Mem0Credential",
    "Mem0OSSConfiguration",
    "Mem0PlatformConfiguration",
    "MemoryAccess",
    "MemoryErrorCode",
    "MemoryProviderDefinition",
    "MemoryRecord",
    "MemoryStoreError",
    "Origin",
    "RecordFilter",
    "RecordMetadata",
    "RecordPage",
    "RecordStore",
    "SearchableFileStore",
    "SupermemoryConfiguration",
    "SupermemoryCredential",
    "SupermemoryStore",
    "describe",
    "validate_directory",
    "validate_path",
    "validate_record_text",
]

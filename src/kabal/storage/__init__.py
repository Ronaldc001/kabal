"""Storage layer for DuckDB project files and catalog management."""

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import (
    ProjectDatabase,
    ProjectLockedError,
    StorageError,
)
from kabal.storage.schema import (
    CURRENT_SCHEMA_VERSION,
    DatabaseVersionError,
    init_database_schema,
    migrate_database,
    register_migration,
)
from kabal.storage.service import ImportResult, ImportService

__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "CatalogManager",
    "DatabaseVersionError",
    "ImportResult",
    "ImportService",
    "ProjectDatabase",
    "ProjectLockedError",
    "StorageError",
    "init_database_schema",
    "migrate_database",
    "register_migration",
]

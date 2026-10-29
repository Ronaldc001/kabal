"""Concurrency and thread-safety tests for ProjectDatabase and CatalogManager."""

from __future__ import annotations

import concurrent.futures
import threading
from pathlib import Path

import duckdb

from kabal.storage.catalog import CatalogManager
from kabal.storage.database import ProjectDatabase


def test_concurrent_duckdb_reads_and_writes(tmp_path: Path) -> None:
    """Verify that multiple concurrent threads can read and write to ProjectDatabase without collision."""
    db_path = tmp_path / "test_concurrency.batdb"
    db = ProjectDatabase.create_new(db_path)
    catalog = CatalogManager(db)

    # Insert a sample experiment
    exp_id = catalog.create_experiment(
        name="Concurrent Test Exp",
        batch="B_CONC",
        cell_id="CELL_1",
    )

    errors: list[Exception] = []
    num_threads = 10
    iterations_per_thread = 20

    def worker(worker_id: int) -> None:
        try:
            for i in range(iterations_per_thread):
                # 1. Read metadata
                v = db.get_meta("schema_version")
                assert v is not None

                # 2. Write metadata
                key = f"thread_key_{worker_id}_{i}"
                db.set_meta(key, f"val_{worker_id}_{i}")
                assert db.get_meta(key) == f"val_{worker_id}_{i}"

                # 3. Query catalog
                exps = catalog.search_experiments()
                assert len(exps) >= 1
                assert exps[0]["experiment_id"] == exp_id

                # 4. Direct SQL via db.connection
                row = db.connection.execute("SELECT 1 + 1").fetchone()
                assert row is not None and row[0] == 2
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(t,)) for t in range(num_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert not errors, f"Encountered concurrency errors: {errors}"
    db.close()


def test_concurrent_raw_connection_catalog_manager(tmp_path: Path) -> None:
    """Verify CatalogManager initialized with raw DuckDBPyConnection also supports concurrent threads."""
    db_path = tmp_path / "test_raw_con.duckdb"
    con = duckdb.connect(str(db_path))
    from kabal.storage.schema import init_database_schema

    init_database_schema(con)
    catalog = CatalogManager(con)

    errors: list[Exception] = []

    def worker(worker_id: int) -> None:
        try:
            for i in range(15):
                # Execute queries using thread-local cursor
                res = catalog.con.execute("SELECT ? * 2", [worker_id]).fetchone()
                assert res is not None and res[0] == worker_id * 2
                catalog.search_experiments()
        except Exception as e:  # noqa: BLE001
            errors.append(e)

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as executor:
        futures = [executor.submit(worker, i) for i in range(8)]
        for f in concurrent.futures.as_completed(futures):
            f.result()

    assert not errors, f"Encountered concurrency errors: {errors}"
    con.close()

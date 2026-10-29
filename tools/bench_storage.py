"""Storage benchmarking tool for Kabal.

Measures:
- DuckDB v6 vs Parquet (zstd levels 3, 9, 19) storage footprints.
- Fair load benchmark with detailed breakdown:
    - Read (raw table/parquet query)
    - Merge (time offset application and time alignment)
    - Derive (segmentation, vectorized trapezoidal capacity/energy integration, C-rates)
- Lossless delta encoding for timestamps in Parquet.
"""

from __future__ import annotations

import argparse
import shutil
import time
from pathlib import Path
from typing import Any

import duckdb
import numpy as np

from kabal.core.model import TIME_COL
from kabal.core.segmentation import segment_timeseries
from kabal.storage.database import ProjectDatabase

DEFAULT_DUMP = Path(r"C:\Users\ronal\AppData\Local\Temp\kabal_step0\dump3_copy.batdb")
WORK_DIR = Path(r"C:\Users\ronal\AppData\Local\Temp\kabal_step0")
MIGRATED_DB = WORK_DIR / "dump3_v6_optimized.batdb"


def prepare_optimized_v6_db(source_db: Path = DEFAULT_DUMP) -> tuple[int, int]:
    """Create fresh v6 migrated and compacted database from source."""
    if not source_db.exists():
        raise FileNotFoundError(f"Source database not found: {source_db}")

    if MIGRATED_DB.exists():
        MIGRATED_DB.unlink()
    for p in WORK_DIR.glob("dump3_v6_optimized*"):
        try:
            p.unlink()
        except OSError:
            pass

    shutil.copy2(source_db, MIGRATED_DB)
    db = ProjectDatabase.open(MIGRATED_DB)
    old_sz, new_sz = db.compact()
    db.close()
    return old_sz, new_sz


def benchmark_duckdb_breakdown(iterations: int = 10) -> dict[str, Any]:
    """Measure DuckDB load times with separate read, merge, derive breakdown."""
    con = duckdb.connect(str(MIGRATED_DB), read_only=True)

    def load_exp_breakdown(exp_id: str) -> tuple[float, float, float, int]:
        # 1. Fetch canonical cycling members
        members = con.execute(
            """
            SELECT m.dataset_id, m.sequence_order, m.time_offset_s
            FROM experiment_members m
            JOIN datasets d ON m.dataset_id = d.dataset_id
            WHERE m.experiment_id = ? AND m.is_canonical = TRUE AND NOT m.is_duplicate
              AND (d.technique IN ('cycling', 'mb', 'gcpl', 'cyc'))
            ORDER BY m.sequence_order ASC, m.dataset_id ASC
            """,
            [exp_id],
        ).fetchall()

        if not members:
            return 0.0, 0.0, 0.0, 0

        # READ phase: single query
        member_ids = [m[0] for m in members]
        placeholders = ", ".join("?" for _ in member_ids)

        t0 = time.perf_counter()
        raw_df = con.execute(
            f"""
            SELECT
                dataset_id, time_s, voltage_V, current_A, step_index, step_type,
                half_cycle, cycle, temperature_C
            FROM timeseries
            WHERE dataset_id IN ({placeholders})
            ORDER BY dataset_id, row_index ASC
            """,
            member_ids,
        ).df()
        t_read = (time.perf_counter() - t0) * 1000.0

        if "temperature_C" in raw_df.columns and raw_df["temperature_C"].isna().all():
            raw_df = raw_df.drop(columns=["temperature_C"])

        # MERGE phase: apply offsets and sort
        t0 = time.perf_counter()
        time_offsets = {m[0]: float(m[2] or 0.0) for m in members}
        for ds_id, offset in time_offsets.items():
            if offset != 0.0:
                mask = raw_df["dataset_id"] == ds_id
                raw_df.loc[mask, TIME_COL] += offset

        concat_df = raw_df.sort_values(by=TIME_COL).reset_index(drop=True)
        concat_df = concat_df.drop(columns=["dataset_id"])
        t_merge = (time.perf_counter() - t0) * 1000.0

        # DERIVE phase: segment_timeseries with vectorized trapezoidal integration
        t0 = time.perf_counter()
        active_mask = concat_df["current_A"].abs() > 1e-9
        first_dir = (
            "charge" if (active_mask.any() and concat_df.loc[active_mask, "current_A"].iloc[0] > 0) else "discharge"
        )
        _segmented_df, _ = segment_timeseries(concat_df, first_half_cycle=first_dir)
        t_derive = (time.perf_counter() - t0) * 1000.0

        return t_read, t_merge, t_derive, len(concat_df)

    # Warmup
    load_exp_breakdown("EXP-0003")

    # 1 Experiment: EXP-0003
    times_1 = []
    rows_1 = 0
    for _ in range(iterations):
        r, m, d, n = load_exp_breakdown("EXP-0003")
        times_1.append((r, m, d, r + m + d))
        rows_1 = n

    # 3 Experiments: EXP-0003, EXP-0004, EXP-0005
    times_3 = []
    rows_3 = 0
    for _ in range(iterations):
        r_tot, m_tot, d_tot = 0.0, 0.0, 0.0
        n_tot = 0
        for eid in ["EXP-0003", "EXP-0004", "EXP-0005"]:
            r, m, d, n = load_exp_breakdown(eid)
            r_tot += r
            m_tot += m
            d_tot += d
            n_tot += n
        times_3.append((r_tot, m_tot, d_tot, r_tot + m_tot + d_tot))
        rows_3 = n_tot

    con.close()

    arr1 = np.array(times_1)
    arr3 = np.array(times_3)

    return {
        "1_exp_rows": rows_1,
        "1_exp_read_ms": float(np.mean(arr1[:, 0])),
        "1_exp_merge_ms": float(np.mean(arr1[:, 1])),
        "1_exp_derive_ms": float(np.mean(arr1[:, 2])),
        "1_exp_total_ms": float(np.mean(arr1[:, 3])),
        "3_exp_rows": rows_3,
        "3_exp_read_ms": float(np.mean(arr3[:, 0])),
        "3_exp_merge_ms": float(np.mean(arr3[:, 1])),
        "3_exp_derive_ms": float(np.mean(arr3[:, 2])),
        "3_exp_total_ms": float(np.mean(arr3[:, 3])),
    }


def benchmark_parquet_breakdown(iterations: int = 10) -> dict[str, Any]:
    """Export to Parquet (zstd 3, 9, 19) and benchmark fair read, merge, derive breakdown."""
    con = duckdb.connect(str(MIGRATED_DB), read_only=True)

    exp_map = {
        "EXP-0003": [
            r[0]
            for r in con.execute(
                "SELECT dataset_id FROM experiment_members WHERE experiment_id = 'EXP-0003'"
            ).fetchall()
        ],
        "EXP-0004": [
            r[0]
            for r in con.execute(
                "SELECT dataset_id FROM experiment_members WHERE experiment_id = 'EXP-0004'"
            ).fetchall()
        ],
        "EXP-0005": [
            r[0]
            for r in con.execute(
                "SELECT dataset_id FROM experiment_members WHERE experiment_id = 'EXP-0005'"
            ).fetchall()
        ],
    }

    # Fetch time offsets
    offsets = {}
    for r in con.execute("SELECT dataset_id, time_offset_s FROM experiment_members").fetchall():
        offsets[r[0]] = float(r[1] or 0.0)

    levels = [3, 9, 19]
    results: dict[str, Any] = {}

    for lvl in levels:
        pq_path = (WORK_DIR / f"timeseries_zstd_lvl{lvl}.parquet").as_posix()
        con.execute(f"""
            COPY (SELECT * FROM timeseries ORDER BY dataset_id, row_index)
            TO '{pq_path}' (
                FORMAT PARQUET,
                COMPRESSION 'ZSTD',
                COMPRESSION_LEVEL {lvl},
                ROW_GROUP_SIZE 100000
            );
        """)
        file_size = Path(pq_path).stat().st_size

        reader_con = duckdb.connect(":memory:")

        def load_parquet_exp(
            exp_id: str,
            rc: duckdb.DuckDBPyConnection = reader_con,
            path: str = pq_path,
        ) -> tuple[float, float, float, int]:
            member_ids = exp_map[exp_id]
            placeholders = ", ".join(f"'{m}'" for m in member_ids)

            # READ phase from Parquet
            t0 = time.perf_counter()
            raw_df = rc.execute(
                f"SELECT * FROM read_parquet('{path}') WHERE dataset_id IN ({placeholders}) ORDER BY dataset_id, row_index ASC"
            ).fetchdf()
            t_read = (time.perf_counter() - t0) * 1000.0

            if "temperature_C" in raw_df.columns and raw_df["temperature_C"].isna().all():
                raw_df = raw_df.drop(columns=["temperature_C"])

            # MERGE phase
            t0 = time.perf_counter()
            for ds_id in member_ids:
                off = offsets.get(ds_id, 0.0)
                if off != 0.0:
                    mask = raw_df["dataset_id"] == ds_id
                    raw_df.loc[mask, TIME_COL] += off
            concat_df = raw_df.sort_values(by=TIME_COL).reset_index(drop=True)
            concat_df = concat_df.drop(columns=["dataset_id"])
            t_merge = (time.perf_counter() - t0) * 1000.0

            # DERIVE phase
            t0 = time.perf_counter()
            active_mask = concat_df["current_A"].abs() > 1e-9
            first_dir = (
                "charge" if (active_mask.any() and concat_df.loc[active_mask, "current_A"].iloc[0] > 0) else "discharge"
            )
            _segmented_df, _ = segment_timeseries(concat_df, first_half_cycle=first_dir)
            t_derive = (time.perf_counter() - t0) * 1000.0

            return t_read, t_merge, t_derive, len(concat_df)

        # Warmup
        load_parquet_exp("EXP-0003")

        # 1 Exp
        t1_list = []
        r1_cnt = 0
        for _ in range(iterations):
            r, m, d, n = load_parquet_exp("EXP-0003")
            t1_list.append((r, m, d, r + m + d))
            r1_cnt = n

        # 3 Exps
        t3_list = []
        r3_cnt = 0
        for _ in range(iterations):
            r_tot, m_tot, d_tot = 0.0, 0.0, 0.0
            n_tot = 0
            for eid in ["EXP-0003", "EXP-0004", "EXP-0005"]:
                r, m, d, n = load_parquet_exp(eid)
                r_tot += r
                m_tot += m
                d_tot += d
                n_tot += n
            t3_list.append((r_tot, m_tot, d_tot, r_tot + m_tot + d_tot))
            r3_cnt = n_tot

        reader_con.close()

        arr1 = np.array(t1_list)
        arr3 = np.array(t3_list)

        results[f"zstd_lvl_{lvl}"] = {
            "size_bytes": file_size,
            "size_MB": file_size / (1024 * 1024),
            "1_exp_rows": r1_cnt,
            "1_exp_read_ms": float(np.mean(arr1[:, 0])),
            "1_exp_merge_ms": float(np.mean(arr1[:, 1])),
            "1_exp_derive_ms": float(np.mean(arr1[:, 2])),
            "1_exp_total_ms": float(np.mean(arr1[:, 3])),
            "3_exp_rows": r3_cnt,
            "3_exp_read_ms": float(np.mean(arr3[:, 0])),
            "3_exp_merge_ms": float(np.mean(arr3[:, 1])),
            "3_exp_derive_ms": float(np.mean(arr3[:, 2])),
            "3_exp_total_ms": float(np.mean(arr3[:, 3])),
        }

    # Delta encoded time_s
    pq_path_delta = (WORK_DIR / "timeseries_zstd_lvl9_delta_int_us.parquet").as_posix()
    con.execute(f"""
        COPY (
            SELECT
                dataset_id,
                row_index,
                CAST(ROUND(time_s * 1000000) AS BIGINT) AS time_us,
                voltage_V,
                current_A,
                step_index,
                step_type,
                half_cycle,
                cycle,
                temperature_C
            FROM timeseries
            ORDER BY dataset_id, row_index
        ) TO '{pq_path_delta}' (
            FORMAT PARQUET,
            COMPRESSION 'ZSTD',
            COMPRESSION_LEVEL 9,
            ROW_GROUP_SIZE 100000
        );
    """)
    file_size_delta = Path(pq_path_delta).stat().st_size
    results["zstd_lvl_9_int_us"] = {
        "size_bytes": file_size_delta,
        "size_MB": file_size_delta / (1024 * 1024),
    }

    con.close()
    return results


def main() -> None:
    parser = argparse.ArgumentParser(description="Kabal storage benchmark")
    parser.add_argument("--source", type=Path, default=DEFAULT_DUMP, help="Source database dump")
    parser.add_argument("--iterations", type=int, default=10, help="Benchmark iterations")
    args = parser.parse_args()

    print("=== Step 1: Prepare v6 Migrated and Compacted Database ===")
    old_sz, new_sz = prepare_optimized_v6_db(args.source)
    print(f"Original size:  {old_sz:,} bytes ({old_sz / (1024 * 1024):.2f} MB)")
    print(f"Compacted size: {new_sz:,} bytes ({new_sz / (1024 * 1024):.2f} MB)")
    print(f"Reduction:      {(1.0 - new_sz / old_sz) * 100:.2f}%")

    print("\n=== Step 2: Fair DuckDB Load Times Breakdown ===")
    ddb_res = benchmark_duckdb_breakdown(iterations=args.iterations)
    print("1 Experiment (EXP-0003):")
    print(f"  Rows:   {ddb_res['1_exp_rows']:,}")
    print(f"  Read:   {ddb_res['1_exp_read_ms']:.2f} ms")
    print(f"  Merge:  {ddb_res['1_exp_merge_ms']:.2f} ms")
    print(f"  Derive: {ddb_res['1_exp_derive_ms']:.2f} ms")
    print(f"  Total:  {ddb_res['1_exp_total_ms']:.2f} ms")
    print("\n3 Experiments (Compare: EXP-0003, EXP-0004, EXP-0005):")
    print(f"  Rows:   {ddb_res['3_exp_rows']:,}")
    print(f"  Read:   {ddb_res['3_exp_read_ms']:.2f} ms")
    print(f"  Merge:  {ddb_res['3_exp_merge_ms']:.2f} ms")
    print(f"  Derive: {ddb_res['3_exp_derive_ms']:.2f} ms")
    print(f"  Total:  {ddb_res['3_exp_total_ms']:.2f} ms")

    print("\n=== Step 3: Fair Parquet Load Times Breakdown ===")
    pq_res = benchmark_parquet_breakdown(iterations=args.iterations)
    for k, v in pq_res.items():
        print(f"\n{k}:")
        for sub_k, sub_v in v.items():
            if isinstance(sub_v, float):
                print(f"  {sub_k}: {sub_v:.2f}")
            else:
                print(f"  {sub_k}: {sub_v}")


if __name__ == "__main__":
    main()

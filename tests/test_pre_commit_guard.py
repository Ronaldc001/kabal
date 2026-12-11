"""The pre-commit guard refuses real-data files outside tests/data/synthetic/ and files over 5 MB."""

from __future__ import annotations

import importlib.util
import tomllib
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "tools" / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


guard = _load("pre_commit_guard")


def test_instrument_files_refused_outside_synthetic() -> None:
    for path in ("tests/data/a.mpr", "docs/scan.RAW", "x/y/z.cif", "project.batdb", "p.duckdb", "tests/data/xps/s.spe"):
        assert guard.check([(path, 10)]), path


def test_synthetic_folder_and_code_allowed() -> None:
    ok = [("tests/data/synthetic/s.mpt", 100), ("src/kabal/core/x.py", 100), ("docs/a.md", 100), ("README", 5)]
    assert guard.check(ok) == []


def test_size_limit_applies_everywhere() -> None:
    assert guard.check([("tests/data/synthetic/big.xy", guard.MAX_BYTES + 1)])
    assert guard.check([("docs/big.md", guard.MAX_BYTES + 1)])
    assert guard.check([("docs/limit.md", guard.MAX_BYTES)]) == []


def test_link_local_data(tmp_path: Path) -> None:
    link = _load("link_local_data")
    (tmp_path / "sub").mkdir()
    (tmp_path / "sub" / "real_name.txt").write_text("x", encoding="utf-8")
    aliases = tmp_path / "local_aliases.toml"
    aliases.write_text('[aliases]\n"sub/fake.txt" = "sub/real_name.txt"\n"gone.txt" = "missing.txt"\n', encoding="utf-8")
    assert tomllib.loads(aliases.read_text(encoding="utf-8"))["aliases"]
    originals = tmp_path / ".real_data"
    linked, done, missing = link.link_all(tmp_path, aliases, originals)
    assert (linked, done, missing) == (1, 0, ["missing.txt"])
    assert (tmp_path / "sub" / "fake.txt").read_text(encoding="utf-8") == "x"
    assert not (tmp_path / "sub" / "real_name.txt").exists()  # moved out, so a folder listing sees the file once
    assert (originals / "sub" / "real_name.txt").read_text(encoding="utf-8") == "x"
    assert link.link_all(tmp_path, aliases, originals)[:2] == (0, 1)

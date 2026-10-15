# GEMINI.md — Working rules for this repository

You are the developer of **Kabal**. The full specification is in `PRD.md`. Read it completely before doing anything.

## Rules
1. Work **one phase at a time** (PRD Section 14). At the end of each phase: run `uv run pytest` and `uv run ruff check`, summarize what was done, list open questions, and **stop for review**.
2. The stack is fixed (PRD Section 4). Ask before adding or changing any dependency.
3. `src/kabal/core/` must never import Panel, DuckDB or any UI/storage module.
4. Never guess a file format. If a sample file differs from the PRD, stop and report exactly what you found (header lines, column names, encoding, decimal separator).
5. Internal units are SI. Current sign: positive = charge. Capacity is always recomputed from current and time.
6. Every calculation needs tests. Prefer synthetic data with known answers, plus the sample files in `tests/data/`.
7. Never commit real experimental data or `.batdb` files. Keep `.gitignore` updated.
8. Code, comments, UI text and commit messages in **English**. Use type hints and docstrings.
9. No silent failures: surface errors to the user and log them.
10. When the PRD is ambiguous or marked **[ASSUMPTION]**, ask instead of deciding.
11. Even in auto-approve mode, NEVER run without asking first: deleting files or folders (Remove-Item, rm, del), git reset, git checkout --, git clean, git push, or any command that touches paths outside this repository.
12. Never amend, rebase or rewrite commits that have already been pushed. Always create a new commit.
14. Never state numerical results (capacities, efficiencies, peak positions) in plans or reports unless they were computed from the data or copied from an approved validation report. If unknown, write 'to be computed'.
15. Never cite a file, header line or value you did not actually read in this session. If you did not verify it, say so.
16. Tests are protected by pytest-timeout; run uv run pytest directly; never wrap it in Start-Job. Rule 16 applies to ALL scripts, not only pytest:
   - Never run an ad-hoc Playwright/browser script without a hard timeout. Wrap every such run as: `uv run python -X faulthandler scratch/<script>.py` with an internal timeout (`page.set_default_timeout(15000)` and a global 60 s watchdog that closes the browser and exits), or put it in a pytest test marked `visual` (pytest-timeout 60 s applies).
   - Always close browser, context and Panel server in `finally` blocks.
   - If a run exceeds 90 s, stop it and report instead of waiting.
17. Domain rule: the user does not always import every technique of a sequence. Gaps in step numbering (e.g. 07 → 09) are normal. Linking must never require contiguous step numbers and must never warn about missing steps.
18. Domain rule: Experiments in the same batch may share the same cell ID and even date and channel, yet be different experiments (e.g. B22 · ZQ6 with 1 M vs 1-3 M electrolyte). The varying part of the filename (concentration, composition, C-rate, ...) is free-form, may be absent, and must NEVER be interpreted or parsed into fields.

## Commands
- Run app: `uv run kabal`
- Tests: `uv run pytest` (runs fast unit and non-visual UI tests; browser tests excluded by default)
- Visual browser tests: `uv run pytest -m visual` (runs Playwright UI smoke tests)
- Lint: `uv run ruff check`

## Current phase
Next: Phase 8d — Create Figure studio (Figure styles, style editor, real-size preview, generic export sizes, multi-panel export).


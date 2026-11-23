@GEMINI.md

## Startup smoke test before every UI commit (the user's rule, 2026-11-23)

Every round that changes UI code (`src/kabal/ui/`, or anything the app builds at startup) runs `uv run pytest tests/test_smoke.py`
before committing, **even when the round says "do not run tests"** (that instruction covers the other tests). Commit only when it
passes. Reason: round 1123f added `pn.widgets.Toggle(description=...)`, which this Panel version (1.9.4) does not accept, and Kabal
crashed on startup. `Toggle` and `Checkbox` have no `description` parameter here; check `"<param>" in pn.widgets.<Widget>.param` when
unsure.

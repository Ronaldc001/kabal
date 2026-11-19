# Kabal — Battery Cycling Analytics

Kabal is a fast, local-first battery cycling analytics workbench designed for electrochemists and battery researchers.

## Features
- **Lossless Ingestion**: High-speed parsing and storage of BioLogic (`.mpt`, `.mpr`, `.txt`) and Maccor (`.txt`) files into portable DuckDB `.batdb` project files.
- **Experiment Linking**: Intelligent grouping of Modulo Bat (MB) half-cycles and PEIS steps into unified, continuous experiments.
- **Visual Requirements System**: Real-time evaluation of data requirements (READY, INFO, WARNING, BLOCKED) per analysis.
- **XRD**: STOE WinXPOW `.raw`, ASCII and PANalytical `.xrdml` patterns next to the electrochemistry (baselines, peak fitting, reference phases, operando maps). XRD is a technique of an experiment, not a mode: import it with the same **Import data** button (files are recognised by content), see it as a card in the Experiment view, and compare it in Compare. CIF reference phases need the optional extra `uv sync --extra xrd` ([gemmi](https://github.com/project-gemmi/gemmi), licence MPL-2.0, used unmodified as a library).
- **Catalog & Metadata**: Hierarchical tree navigation (`Batch -> Experiment -> Datasets`), duplicate resolution, and visual metadata inspection.

---

## Getting Started

### Local Setup
Ensure [uv](https://astral.sh/uv) is installed:

```bash
# Clone the repository
git clone https://github.com/Ronaldc001/kabal.git
cd kabal

# Install dependencies and sync environment
uv sync

# Run the Kabal desktop application
uv run kabal

# Run test suite (unit and non-visual tests)
uv run pytest

# Run browser-based visual smoke tests (Playwright)
uv run pytest -m visual

# Run linter
uv run ruff check
```

---

## Run in Codespaces

Kabal includes full first-class support for **GitHub Codespaces**:

1. Click **Code** -> **Codespaces** -> **Create codespace on master** in GitHub.
2. The devcontainer automatically installs `uv`, restores all dependencies, and forwards port `5006`. It also installs a browser
   for the ⤓ Export (kaleido renders SVG / PDF / PNG / TIFF on the server): Chrome for Testing (`kaleido_get_chrome`) with the
   Linux libraries it needs, or the Debian `chromium` package if that download fails (`.devcontainer/post-create.sh`). Check it at
   any time with `uv run python .devcontainer/check_export.py`. Without a browser on the server, the Export dialog makes PNG and SVG
   in your own browser at the template's size and dpi and says so; TIFF and PDF need the server browser. In an existing codespace,
   run **Rebuild Container** once to get the browser.
3. Start the application:
   ```bash
   uv run kabal
   ```
4. When running inside Codespaces:
   - `--no-browser` is enabled automatically.
   - The websocket origin for `*.app.github.dev` is configured so the web page loads without blank screens.
   - Native OS dialogs automatically switch to in-browser upload (`FileInput`).
   - A **"Download .batdb"** button appears in the top toolbar so you can download your project database directly to your local computer.

"""Import Dialog modal with candidate preview, cue breakdown, and background ingestion.

Per PRD Section 6.5, Section 11.3, and Phase 4 specifications:
- Lists candidate files with detected instrument, technique, suggested batch/cell (amber),
  mass status (4.928 mg amber for XCL08; red when missing).
- Proposed experiment grouping with confidence and explicit 7-cue breakdown:
  weight × score = contribution (and total).
- No values from filenames other than batch and cell_id (no labels like "(TiS2)").
- Ingestion runs in a background thread with live progress bar; UI never freezes.
- Fallback browser FileInput widget for Codespaces/headless environments.
"""

from __future__ import annotations

import html
import logging
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import pandas as pd
import panel as pn
import param

from kabal.core.analysis.rate import PROGRAMMED_TOLERANCE, dominant_current_A, format_current, is_rate_series
from kabal.core.detect import companion_export_of, detect_file_format
from kabal.core.linking import (
    LINKING_WEIGHTS,
    ExperimentGroup,
    ExperimentMember,
    extract_filename_metadata,
    group_datasets_into_experiments,
)
from kabal.core.model import CYCLE_COL, DatasetMetadata
from kabal.core.parsers import parse_file
from kabal.core.parsers.biologic_loop import parse_biologic_loop
from kabal.core.parsers.biologic_mps import (
    attach_protocols,
    parse_biologic_mps,
    programmed_current_A,
    sibling_settings_files,
)
from kabal.core.xps.detect import detect_xps_format
from kabal.core.xrd.detect import detect_xrd_format
from kabal.storage.catalog import CatalogManager
from kabal.storage.service import ImportService
from kabal.ui.busy import get_busy_controller, run_busy
from kabal.ui.xps_import_section import XpsImportSection
from kabal.ui.xrd_import_section import XrdImportSection

logger = logging.getLogger(__name__)


class ImportDialog(param.Parameterized):
    """Modal dialog for reviewing file detections, auto-linking scores, and storing data."""

    catalog = param.Parameter(default=None)
    import_service = param.Parameter(default=None)
    is_open = param.Boolean(default=False)
    candidate_paths = param.List(default=[])
    on_import_finished = param.Parameter(default=None)

    def __init__(
        self,
        catalog: CatalogManager | None = None,
        import_service: ImportService | None = None,
        **params: Any,
    ) -> None:
        super().__init__(catalog=catalog, import_service=import_service, **params)
        self._parsed_items: list[tuple[Any, DatasetMetadata, list[str], Path]] = []
        self._loop_items: list[tuple[Path, list[int]]] = []
        self._failed_items: list[tuple[Path, str]] = []
        #: Phase 12a: EC-Lab settings files (.mps) read with this import, helper files that are not datasets (.mps, .mpl, partial
        #: text exports next to their .mpr) with what is done with them, and the series roots the user chose NOT to assemble
        self._protocols: list[Any] = []
        self._helper_items: list[tuple[Path, str]] = []
        self._split_series: set[str] = set()
        self._groups: list[ExperimentGroup] = []
        self._existing_duplicates: dict[str, dict[str, Any]] = {}
        self._duplicate_actions: dict[str, str] = {}
        self._existing_extensions: dict[str, dict[str, Any]] = {}
        self._extension_actions: dict[str, str] = {}
        self._empty_file_actions: dict[str, str] = {}
        #: the XRD files of the import (recognised by content), reviewed in their own card of this dialog (Phase 11b)
        self.xrd = XrdImportSection(lambda: self.catalog)
        #: ids of the XRD scans stored by the last import (the app opens the first one)
        self.last_xrd_scan_ids: list[str] = []
        #: the XPS files of the import (PHI MultiPak, recognised by content), in their own card (Phase 14a)
        self.xps = XpsImportSection(lambda: self.catalog)
        #: ids of the XPS acquisitions stored by the last import (the app opens the first one)
        self.last_xps_ids: list[str] = []
        self._modal_content = pn.Column(
            sizing_mode="stretch_both",
            min_height=520,
            styles={
                "width": "100%",
                "height": "100%",
                "display": "flex",
                "flex-direction": "column",
                "flex": "1 1 auto",
                "min-height": "0",
                "overflow": "hidden",
                "padding": "0px",
                "box-sizing": "border-box",
            },
        )
        self._progress_bar = pn.widgets.Progress(value=0, max=100, sizing_mode="stretch_width", visible=False)
        self._status_text = pn.pane.Markdown("", visible=False)
        self._dialog_body: pn.Column | None = None
        self.template: Any | None = None
        self.is_importing: bool = False

    @property
    def modal(self) -> pn.Column:
        """Return the layout content for the template modal."""
        return self._modal_content

    def panel(self) -> pn.Column:
        """Return the layout content for the template modal."""
        return self._modal_content

    def open_for_files(self, file_paths: list[Path]) -> None:
        """Parse files, run deduplication & linking, and open the dialog."""
        if get_busy_controller().is_busy:
            return
        logger.info("ImportDialog: received %d file path(s)", len(file_paths))
        self.candidate_paths = [Path(p) for p in file_paths if Path(p).is_file()]
        if not self.candidate_paths:
            logger.warning("ImportDialog: 0 existing files in candidate_paths")
            return

        # Reading the files can take many seconds (a rate series, a folder): it runs off the event loop under the busy indicator
        # ("Reading k/N · file", with a bar), and the dialog is drawn and opened once it is done (no sleeping page, no empty dialog).
        controller = get_busy_controller()
        n = len(self.candidate_paths)

        def _read() -> Any:
            def progress(k: int, total: int, name: str) -> None:
                controller.report_progress(f"Reading {k}/{total} · {name}", (k - 1) / max(total, 1) * 0.9)

            self._parse_and_group_candidates(progress=progress)
            controller.report_progress("Preparing the review…", 0.95)
            return self._show_review

        run_busy(_read, label=f"Reading 1/{n} · {self.candidate_paths[0].name}", delay_ms=0)

    def _show_review(self) -> None:
        """Draw the review dialog from what ``_parse_and_group_candidates`` found and open it (on the event loop)."""
        self._modal_content.visible = True
        self._render_dialog_contents()
        self.is_open = True
        if self.template is not None and hasattr(self.template, "open_modal"):
            self.template.open_modal()
        logger.info(
            "Review dialog opened: %d parsed items, %d loop helper items, %d failed items",
            len(self._parsed_items),
            len(self._loop_items),
            len(self._failed_items),
        )

    def open_browser_upload(self) -> None:
        """Open modal with browser FileInput widget (for Codespaces/headless)."""
        logger.info("Opening review dialog in browser upload mode")
        self._modal_content.visible = True
        self._render_browser_upload_view()
        self.is_open = True
        if self.template is not None and hasattr(self.template, "open_modal"):
            self.template.open_modal()

    def _render_browser_upload_view(self) -> None:
        """Render FileInput upload form for browser environments."""
        self._modal_content.clear()

        header = pn.pane.Markdown("### 📂 Upload Battery Data Files (Browser Mode)")
        desc = pn.pane.Markdown(
            "Select or drop data files from your computer: electrochemistry (`.mpt`, `.mpr`, `.txt`, `.csv`), XRD patterns "
            "(STOE `.raw`, ASCII `.xy` `.dat` `.xye`, PANalytical `.xrdml`) and XPS (PHI MultiPak `.spe`). What a file is is decided by "
            "its content."
        )

        file_input = pn.widgets.FileInput(
            accept=".mpt,.mpr,.txt,.csv,.raw,.xy,.dat,.xye,.xrdml,.spe,.pro",
            multiple=True,
            sizing_mode="stretch_width",
        )

        upload_btn = pn.widgets.Button(name="Process Uploaded Files", button_type="primary", disabled=True)
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default")

        def on_files_selected(_event: Any) -> None:
            upload_btn.disabled = not bool(file_input.filename)

        file_input.param.watch(on_files_selected, "value")

        def on_upload_click(_event: Any) -> None:
            if not file_input.filename:
                return

            import tempfile

            temp_dir = Path(tempfile.mkdtemp(prefix="kabal_upload_"))
            saved_paths: list[Path] = []

            filenames = file_input.filename if isinstance(file_input.filename, list) else [file_input.filename]
            values = file_input.value if isinstance(file_input.value, list) else [file_input.value]

            for fname, val in zip(filenames, values, strict=False):
                p = temp_dir / fname
                p.write_bytes(val)
                saved_paths.append(p)

            self.open_for_files(saved_paths)

        upload_btn.on_click(on_upload_click)

        def on_cancel(_event: Any) -> None:
            self.is_open = False
            if self.template is not None and hasattr(self.template, "close_modal"):
                self.template.close_modal()

        cancel_btn.on_click(on_cancel)

        self._modal_content.extend([header, desc, file_input, pn.Row(upload_btn, cancel_btn, margin=(15, 0, 0, 0))])

    def _parse_and_group_candidates(self, progress: Callable[[int, int, str], None] | None = None) -> None:
        """Sniff and parse files, then run experiment grouping & duplicate detection.

        ``progress(k, n, file name)`` is called when each candidate file starts (it may run in a worker thread)."""
        self._parsed_items = []
        self._loop_items = []
        self._failed_items = []
        self._protocols = []
        self._helper_items = []
        self._split_series = set()
        self._existing_duplicates = {}
        self._duplicate_actions = {}
        self._existing_extensions = {}
        self._extension_actions = {}
        self._empty_file_actions = {}
        datasets_for_linking: list[tuple[Any, DatasetMetadata]] = []
        self.xrd.reset()
        self.xps.reset()

        for k_file, p in enumerate(self.candidate_paths, start=1):
            if progress is not None:
                progress(k_file, len(self.candidate_paths), p.name)
            # XPS and XRD files are recognised by content before the electrochemistry detectors look at the file
            if detect_xps_format(p) is not None:
                self.xps.add(p)
                continue
            if detect_xrd_format(p) is not None:
                self.xrd.add(p)
                continue
            fmt = detect_file_format(p)
            if fmt == "biologic_loop":
                try:
                    indices = parse_biologic_loop(p)
                    self._loop_items.append((p, indices))
                except (ValueError, OSError, RuntimeError) as e:
                    self._failed_items.append((p, str(e)))
                continue
            if fmt == "biologic_mps":
                try:
                    self._protocols.append(parse_biologic_mps(p))
                    self._helper_items.append((p, "EC-Lab settings (protocol)"))
                except (ValueError, OSError) as e:
                    self._failed_items.append((p, str(e)))
                continue
            if fmt == "biologic_log":
                self._helper_items.append((p, "EC-Lab log: not needed"))
                continue
            if fmt == "generic":
                source_mpr = companion_export_of(p, self.candidate_paths)
                if source_mpr:
                    self._helper_items.append((p, f"partial export of {source_mpr}"))
                    continue

            try:
                df, meta, warns = parse_file(p)
                self._parsed_items.append((df, meta, warns, p))
                is_undecoded = meta.header_extra and meta.header_extra.get("status") == "undecoded"
                if len(df) == 0 and not is_undecoded:
                    self._empty_file_actions[p.name] = "Skip"

                # Check if this file is an extension or duplicate of a dataset ALREADY in the project
                matched_ext = None
                matched_dup = None
                if self.import_service:
                    matched_ext = self.import_service._find_existing_value_extension(df, meta, p)
                    if not matched_ext:
                        matched_dup = self.import_service._find_existing_value_duplicate(df, meta, p)

                if matched_ext:
                    self._existing_extensions[p.name] = matched_ext
                    self._extension_actions[p.name] = "Update existing"
                    # Do NOT add to datasets_for_linking so it won't be listed as a new proposed experiment
                elif matched_dup:
                    self._existing_duplicates[p.name] = matched_dup
                    self._duplicate_actions[p.name] = "Skip"
                    # Do NOT add to datasets_for_linking so it won't be listed as a new proposed experiment
                else:
                    datasets_for_linking.append((df, meta))
            except (ValueError, OSError, RuntimeError) as e:
                # Requirement 5: Undecodable .mpr (e.g. PEIS with column 175)
                if p.suffix.lower() == ".mpr":
                    fn_meta = extract_filename_metadata(p.name)
                    warn_msg = "This .mpr version is not supported yet. Please export as .mpt from EC-Lab."
                    meta = DatasetMetadata(
                        dataset_id=str(uuid.uuid4()),
                        name=p.name,
                        source_filename=p.name,
                        instrument="biologic",
                        technique=fn_meta.get("technique") or "undecoded",
                        tags="undecoded",
                        notes="",
                        parser_warnings=[warn_msg],
                        header_extra={"status": "undecoded", "error": str(e)},
                    )
                    df = pd.DataFrame()
                    self._parsed_items.append((df, meta, [warn_msg], p))
                    datasets_for_linking.append((df, meta))
                else:
                    self._failed_items.append((p, str(e)))
                    logger.warning("Error parsing candidate file %s: %s", p.name, e)

        # Phase 12b: the series' .mps next to the data files, when it was not selected
        selected = list(self.candidate_paths)
        for sib in sibling_settings_files(selected, selected):
            try:
                self._protocols.append(parse_biologic_mps(sib))
                self._helper_items.append((sib, "EC-Lab settings found next to the data files (not selected)"))
            except (ValueError, OSError) as e:
                logger.warning("Could not read settings file %s: %s", sib.name, e)
        # Programmed protocol of each data file (Phase 12a), then linking & deduplication only on new candidate datasets
        if self._protocols:
            for warn in attach_protocols(datasets_for_linking, self._protocols):
                logger.warning(warn)
        self._groups = group_datasets_into_experiments(datasets_for_linking)

    def _rate_series_section(self, grp: ExperimentGroup, members: list[ExperimentMember]) -> pn.Column | None:
        """Phase 12a: when the cycling files of one proposed experiment run at different currents, list them in step order with the
        programmed current (EC-Lab .mps, when imported) and the measured one, and let the user confirm or decline the assembly.

        Declining puts the series root in ``self._split_series``: each file then becomes its own experiment at import."""
        cycling = [m for m in members if not m.is_duplicate and m.technique == "cycling"]
        currents = [dominant_current_A(m.df) for m in cycling]
        if len(cycling) < 2 or not is_rate_series(currents):
            return None
        rows_html: list[str] = []
        n_disagree = 0
        for m, measured in zip(cycling, currents, strict=True):
            step = (m.metadata.header_extra or {}).get("ec_lab_protocol") or {}
            programmed = programmed_current_A(step)
            n_cycles = int(m.df[CYCLE_COL].max()) if m.df is not None and len(m.df) and CYCLE_COL in m.df else 0
            fn = extract_filename_metadata(m.metadata.source_filename or "")
            step_txt = f"{fn['sequence_index']:02d} {fn['technique'] or ''}" if fn.get("sequence_index") is not None else "—"
            check = ""
            if programmed and measured:
                dev = abs(measured - programmed) / programmed
                if dev > PROGRAMMED_TOLERANCE:
                    n_disagree += 1
                    check = f"<span class='kabal-status-badge kabal-badge-amber'>differs {dev * 100:.1f} %</span>"
                else:
                    check = "<span style='color:#16a34a;'>✓ matches</span>"
            expected = step.get("executions")
            cycles_txt = f"{n_cycles}" + (f" / {expected} programmed" if expected else "")
            rows_html.append(
                "<tr>"
                f"<td style='font-family:monospace;'>{html.escape(step_txt)}</td>"
                f"<td style='font-family:monospace;'>{html.escape(format_current(programmed)) if programmed else '—'}</td>"
                f"<td style='font-family:monospace;'>{html.escape(format_current(measured))}</td>"
                f"<td style='font-family:monospace;'>{html.escape(cycles_txt)}</td>"
                f"<td>{check}</td>"
                "</tr>"
            )
        source = next(
            ((m.metadata.header_extra or {}).get("ec_lab_protocol", {}).get("settings_file") for m in cycling
             if (m.metadata.header_extra or {}).get("ec_lab_protocol")),
            None,
        )  # fmt: skip
        order_note = (
            "Order: EC-Lab step number (NN)." if all(m.sequence_index is not None for m in cycling) else "Order: start time."
        )
        source_note = f"Programmed currents from {html.escape(source)}." if source else "No EC-Lab settings file (.mps) in this import."
        table = (
            "<table class='kabal-rate-series-table' style='font-size:0.82rem; border-collapse:collapse; width:100%;'>"
            "<tr style='text-align:left; color:#475569;'><th>Step</th><th>Programmed</th><th>Measured</th><th>Cycles</th><th></th></tr>"
            + "".join(rows_html)
            + "</table>"
        )
        warn = (
            f"<div style='color:#b45309; font-size:0.8rem; margin-top:4px;'>⚠ {n_disagree} file(s): measured current differs from the "
            f"programmed one by more than {PROGRAMMED_TOLERANCE * 100:.0f} %.</div>"
            if n_disagree
            else ""
        )
        info = pn.pane.HTML(
            f"<div style='margin-top:8px;'><div style='font-size:0.85rem; font-weight:600; color:#334155;'>Rate series: "
            f"{len(cycling)} files at different currents, one cell</div>{table}"
            f"<div style='font-size:0.78rem; color:#64748b; margin-top:4px;'>{order_note} {source_note} Cycles are numbered "
            f"continuously over the series.</div>{warn}</div>",
            sizing_mode="stretch_width",
        )
        assemble = pn.widgets.Checkbox(
            name=f"Assemble these {len(cycling)} files into one experiment",
            value=grp.base_name not in self._split_series,
            css_classes=["kabal-rate-series-assemble"],
        )

        def _on_assemble(event: Any, root: str = grp.base_name) -> None:
            if event.new:
                self._split_series.discard(root)
            else:
                self._split_series.add(root)

        assemble.param.watch(_on_assemble, "value")
        return pn.Column(info, assemble, sizing_mode="stretch_width", css_classes=["kabal-rate-series"], margin=0)

    def _render_dialog_contents(self) -> None:
        """Render candidate files table, auto-linking review, and score breakdowns."""
        self._modal_content.clear()

        # Match loop helper files to candidate data files by filename stem
        matching_loops: dict[str, tuple[Path, list[int]]] = {}
        matched_loop_names: set[str] = set()
        for loop_p, loop_indices in self._loop_items:
            loop_stem = loop_p.stem.removesuffix("_LOOP")
            for _df, _meta, _warns, p in self._parsed_items:
                if p.stem == loop_stem:
                    matching_loops[p.name] = (loop_p, loop_indices)
                    matched_loop_names.add(loop_p.name)
                    break

        # Region 1: Fixed Header
        header = pn.Row(
            pn.pane.HTML(
                "<h3 style='margin: 0; font-size: 1.15rem; font-weight: 700; color: #0f172a;'>"
                "📥 Review & Confirm Import"
                "</h3>"
            ),
            pn.Spacer(),
            sizing_mode="stretch_width",
            css_classes=["kabal-import-dialog-header"],
            styles={
                "flex": "0 0 auto",
                "background": "#ffffff",
                "padding": "14px 20px",
                "border-bottom": "1px solid #e2e8f0",
                "box-sizing": "border-box",
            },
            margin=0,
        )

        # Region 2 Body Content 1: Proposed Experiment Card(s) FIRST (PRD Phase 8e.3 render-time rules)
        from kabal.core.linking import disambiguate_experiment_labels, format_base_experiment_label

        label_map = disambiguate_experiment_labels(self._groups)
        group_cards: list[pn.viewable.Viewable] = []

        for i, grp in enumerate(self._groups):
            clean_display_name = label_map.get(grp.experiment_id) or format_base_experiment_label(grp)
            is_single_file = len(grp.members) == 1

            if is_single_file:
                confidence_badge = pn.pane.HTML(
                    "<span class='kabal-status-badge kabal-badge-normal' "
                    "style='font-size: 0.85rem; padding: 4px 8px; background: #e2e8f0; color: #475569;'>"
                    "Single file</span>"
                )
                cue_breakdown_card = None
            else:
                confidence_badge = pn.pane.HTML(
                    f"<span class='kabal-status-badge kabal-badge-normal' style='font-size: 0.85rem; padding: 4px 8px;'>"
                    f"Confidence: {grp.link_confidence * 100.0:.0f}%</span>"
                )

                cue_breakdown_rows: list[pn.viewable.Viewable] = [
                    pn.pane.HTML(
                        "<b>Auto-Linking Score Breakdown (PRD Section 6.5.2):</b>",
                        styles={"margin-bottom": "6px", "font-size": "0.9rem"},
                    )
                ]

                rep_member = next((m for m in grp.members if not m.is_duplicate and m.score_breakdown), None)
                if rep_member and rep_member.score_breakdown:
                    sb = rep_member.score_breakdown
                    cues = [
                        ("Absolute Time Interleaving", LINKING_WEIGHTS["time_interleaving"], sb.time_interleaving),
                        ("Filename Base Pattern", LINKING_WEIGHTS["filename_pattern"], sb.filename_pattern),
                        ("Potentiostat Channel Match", LINKING_WEIGHTS["channel"], sb.channel_match),
                        ("Cell ID (Hardware) Match", LINKING_WEIGHTS["cell_id"], sb.cell_id_match),
                        ("Batch Match", LINKING_WEIGHTS["batch"], sb.batch_match),
                        ("Complementary Sign Pair", LINKING_WEIGHTS["complementary_sign"], sb.complementary_sign),
                        ("Cell Metadata Consistency", LINKING_WEIGHTS["metadata_consistency"], sb.metadata_consistency),
                    ]

                    total_contrib = 0.0
                    for label, weight, raw_score in cues:
                        contrib = weight * raw_score
                        total_contrib += contrib
                        cue_breakdown_rows.append(
                            pn.Row(
                                pn.pane.HTML(f"<span style='font-size: 0.85rem;'>• {label}:</span>", width=250),
                                pn.pane.HTML(
                                    f"<span style='font-family: monospace; font-size: 0.85rem;'>"
                                    f"weight {weight:.2f} × score {raw_score:.2f} = <b>{contrib:.3f}</b></span>",
                                    sizing_mode="stretch_width",
                                ),
                                margin=(0, 0, 2, 0),
                            )
                        )

                    cue_breakdown_rows.append(
                        pn.pane.HTML(
                            f"<div style='border-top: 1px solid #cbd5e1; margin-top: 6px; padding-top: 4px; font-weight: 700;'>"
                            f"Total Composite Confidence: {total_contrib:.3f} / 1.000 ({total_contrib * 100.0:.0f}%)"
                            f"</div>"
                        )
                    )

                    cue_breakdown_card = pn.Card(
                        pn.Column(*cue_breakdown_rows),
                        title="Confidence Score Breakdown",
                        collapsed=True,
                        header_background="#f8fafc",
                        sizing_mode="stretch_width",
                    )
                else:
                    cue_breakdown_card = None

            # Mass status (AMBER if unconfirmed)
            canonical_masses = [
                m.metadata.active_mass_g
                for m in grp.members
                if not m.is_duplicate and m.metadata.active_mass_g is not None and m.metadata.active_mass_g > 0
            ]
            if canonical_masses:
                mass_mg = canonical_masses[0] * 1000.0
                is_confirmed = any(bool(m.metadata.mass_confirmed) for m in grp.members if not m.is_duplicate)
                if is_confirmed:
                    mass_badge_html = f"<span class='kabal-status-badge kabal-badge-normal'>{mass_mg:.3f} mg</span>"
                else:
                    mass_badge_html = f"<span class='kabal-status-badge kabal-badge-amber' title='Read from file header (unconfirmed)'>{mass_mg:.3f} mg (unconfirmed)</span>"
            else:
                mass_badge_html = "<span class='kabal-status-badge kabal-badge-red' title='Missing active mass'>Missing (Required)</span>"

            # Description below label
            desc_html = (
                f"<div style='font-size: 0.85rem; color: #64748b; margin-top: 2px;'>{html.escape(grp.description)}</div>"
                if grp.description
                else ""
            )

            # Card Header row: title/description on left, mass badge and confidence on right
            card_title_pane = pn.pane.HTML(
                f"<div>"
                f"<div style='font-size: 1.1rem; font-weight: 700; color: #0f172a;'>{html.escape(clean_display_name)}</div>"
                f"{desc_html}"
                f"</div>",
                sizing_mode="stretch_width",
            )
            card_top_row = pn.Row(
                card_title_pane,
                pn.Spacer(),
                pn.pane.HTML(mass_badge_html),
                confidence_badge,
                sizing_mode="stretch_width",
                styles={"align-items": "center", "gap": "10px"},
            )

            # Notebook ID input
            nb_input = pn.widgets.TextInput(
                name="Lab Notebook ID",
                value=grp.notebook_id or "",
                placeholder="Optional reference (e.g. NB-2026-P42)",
                width=240,
            )

            def on_nb_change(event: Any, g=grp) -> None:
                g.notebook_id = event.new.strip() or None

            nb_input.param.watch(on_nb_change, "value")

            # Step chips (01 OCV, 03 MB, etc.) sorted by step number
            def _member_sort_key(member: ExperimentMember) -> tuple[int, str]:
                fn = Path(member.metadata.source_filename).name
                seq = extract_filename_metadata(fn).get("sequence_index")
                return (seq if seq is not None else 999999, fn)

            sorted_members = sorted(grp.members, key=_member_sort_key)
            step_chips: list[str] = []
            for m in sorted_members:
                fname = Path(m.metadata.source_filename).name
                fn_meta = extract_filename_metadata(fname)
                seq = fn_meta.get("sequence_index")
                tech = fn_meta.get("technique")
                if seq is not None and tech:
                    chip_text = f"{seq:02d} {tech.upper()}"
                elif m.technique:
                    chip_text = m.technique.upper()
                else:
                    chip_text = fname[:14]

                chip_style = (
                    "background: #e2e8f0; color: #1e293b; padding: 2px 8px; border-radius: 4px; "
                    "font-size: 0.8rem; font-weight: 600; display: inline-block; font-family: monospace;"
                )
                step_chips.append(
                    f"<span style='{chip_style}' title='{html.escape(fname)}'>{html.escape(chip_text)}</span>"
                )

            chips_html = " ".join(step_chips)
            merged_note = (
                "<div style='font-size: 0.8rem; color: #64748b; margin-top: 4px;'>*(Merged cycling dataset will be automatically generated)*</div>"
                if grp.merged_dataset
                else ""
            )
            members_summary = pn.pane.HTML(
                f"<div style='margin-top: 8px;'>"
                f"<div style='font-size: 0.85rem; font-weight: 600; color: #334155; margin-bottom: 4px;'>Members ({len(grp.members)}):</div>"
                f"<div style='display: flex; flex-wrap: wrap; gap: 6px;'>{chips_html}</div>"
                f"{merged_note}"
                f"</div>",
                sizing_mode="stretch_width",
            )

            card_items = [
                card_top_row,
                nb_input,
                members_summary,
            ]
            series_section = self._rate_series_section(grp, sorted_members)
            if series_section is not None:
                card_items.append(series_section)
            if cue_breakdown_card is not None:
                card_items.append(cue_breakdown_card)

            grp_card = pn.Card(
                *card_items,
                title=f"Proposed Experiment {i + 1}: {clean_display_name}",
                collapsed=False,
                header_background="#f1f5f9",
                header_color="#0f172a",
                sizing_mode="stretch_width",
                margin=(0, 0, 10, 0),
                css_classes=["kabal-proposed-exp-card"],
            )
            group_cards.append(grp_card)

        # Region 2 Body Content 2: Files (N) collapsed by default with truthful breakdown:
        # "N will import · M raw only (PEIS not yet supported) · K skipped (duplicate / no data) · L loop helpers"
        batch_dup_ds_ids = {m.dataset_id for g in self._groups for m in g.members if m.is_duplicate}
        batch_dup_filenames = {
            p.name for _df, meta, _warns, p in self._parsed_items if meta.dataset_id in batch_dup_ds_ids
        }
        failed_filenames = {p.name for p, _ in self._failed_items}
        loop_filenames = {lp.name for lp, _ in self._loop_items}
        undecoded_filenames = {
            p.name
            for _df, meta, _warns, p in self._parsed_items
            if meta.header_extra and meta.header_extra.get("status") == "undecoded"
        }
        empty_skipped_filenames = {
            p.name
            for df, meta, _warns, p in self._parsed_items
            if len(df) == 0
            and not (meta.header_extra and meta.header_extra.get("status") == "undecoded")
            and self._empty_file_actions.get(p.name, "Skip") == "Skip"
        }
        existing_dup_skipped = {
            p.name
            for p in self.candidate_paths
            if p.name in self._existing_duplicates
            and self._duplicate_actions.get(p.name, "Skip") != "Use this file as source"
        }
        existing_ext_skipped = {
            p.name
            for p in self.candidate_paths
            if p.name in self._existing_extensions and self._extension_actions.get(p.name, "Update existing") == "Skip"
        }

        skipped_filenames = batch_dup_filenames | empty_skipped_filenames | existing_dup_skipped | existing_ext_skipped

        n_loop = len(loop_filenames)
        n_raw_only = len(undecoded_filenames)
        n_skipped = len(skipped_filenames)
        n_failed = len(failed_filenames)
        n_xrd = len(self.xrd.items)
        n_xps = len(self.xps.items)
        n_helper = len(self._helper_items)
        n_will_import = len(self.candidate_paths) - n_loop - n_raw_only - n_skipped - n_failed - n_xrd - n_xps - n_helper

        summary_parts = [
            f"{n_will_import} will import",
        ]
        if n_xrd:
            summary_parts.append(f"{n_xrd} XRD")
        if n_xps:
            summary_parts.append(f"{n_xps} XPS")
        if n_raw_only > 0:
            summary_parts.append(f"{n_raw_only} raw only (undecoded)")
        summary_parts.extend(
            [
                f"{n_skipped} skipped (duplicate / no data)",
                f"{n_loop} loop helpers",
                *([f"{n_helper} EC-Lab helper files"] if n_helper else []),
            ]
        )
        if n_failed > 0:
            summary_parts.append(f"{n_failed} failed")
        summary_line = " · ".join(summary_parts)

        file_rows: list[pn.viewable.Viewable] = []
        header_row = pn.Row(
            pn.pane.HTML("<b>Filename / Technique Step</b>", styles={"flex": "2.8", "min-width": "0"}),
            pn.pane.HTML("<b>Instrument / Tech</b>", styles={"flex": "1.3", "min-width": "0"}),
            pn.pane.HTML("<b>Batch / Cell</b>", styles={"flex": "1.1", "min-width": "0"}),
            pn.pane.HTML("<b>Mass Status</b>", styles={"flex": "1.2", "min-width": "0"}),
            pn.pane.HTML("<b>Status / Action</b>", styles={"flex": "2.0", "min-width": "0"}),
            sizing_mode="stretch_width",
            styles={"border-bottom": "2px solid #cbd5e1", "padding-bottom": "6px", "gap": "10px"},
        )
        file_rows.append(header_row)

        for df, meta, warns, p in self._parsed_items:
            fn_meta = extract_filename_metadata(p.name)
            fn_tech = fn_meta.get("technique")
            display_tech = fn_tech.upper() if fn_tech else meta.technique.upper()
            tech_inst = f"{meta.instrument.capitalize()} · {display_tech}"
            is_undecoded = meta.header_extra and meta.header_extra.get("status") == "undecoded"
            is_empty = len(df) == 0 and not is_undecoded

            if p.name in self._existing_extensions:
                ext = self._existing_extensions[p.name]
                exp_label = ext.get("matched_experiment_name") or ext.get("matched_experiment_id") or "experiment"
                matched_file = ext.get("matched_source_filename") or "existing file"
                add_pts = ext.get("added_points", 0)
                add_cyc = ext.get("added_cycles", 0)

                status_badge = (
                    f"<span class='kabal-status-badge kabal-badge-normal' "
                    f"title='Extended measurement of {exp_label} · {matched_file}: +{add_pts} points / +{add_cyc} cycles'>"
                    f"Updated file: +{add_pts} pts / +{add_cyc} cyc</span>"
                )

                action_sel = pn.widgets.Select(
                    options=["Update existing", "Skip"],
                    value=self._extension_actions.get(p.name, "Update existing"),
                    width=180,
                    styles={"font-size": "0.8rem", "margin-top": "3px"},
                )

                def _make_ext_action_cb(fname=p.name):
                    def _cb(ev: Any) -> None:
                        self._extension_actions[fname] = ev.new

                    return _cb

                action_sel.param.watch(_make_ext_action_cb(), "value")

                status_content = pn.Column(
                    pn.pane.HTML(status_badge),
                    action_sel,
                    sizing_mode="stretch_width",
                    margin=(0, 0, 0, 0),
                )
            elif p.name in self._existing_duplicates:
                dup = self._existing_duplicates[p.name]
                exp_label = dup.get("matched_experiment_id") or dup.get("matched_experiment_name") or "experiment"
                matched_file = dup.get("matched_source_filename") or "existing file"
                has_more_meta = dup.get("has_more_metadata", False)

                status_badge = (
                    f"<span class='kabal-status-badge kabal-badge-amber' "
                    f"title='Duplicate of {exp_label} · {matched_file}'>"
                    f"Duplicate of {exp_label} · {matched_file}</span>"
                )

                if has_more_meta:
                    action_sel = pn.widgets.Select(
                        options=["Skip", "Use this file as source"],
                        value=self._duplicate_actions.get(p.name, "Skip"),
                        width=180,
                        styles={"font-size": "0.8rem", "margin-top": "3px"},
                    )

                    def _make_action_cb(fname=p.name):
                        def _cb(ev: Any) -> None:
                            self._duplicate_actions[fname] = ev.new

                        return _cb

                    action_sel.param.watch(_make_action_cb(), "value")
                    action_widget = action_sel
                else:
                    action_sel = pn.widgets.Select(
                        options=["Skip"],
                        value="Skip",
                        disabled=True,
                        width=180,
                        styles={"font-size": "0.8rem", "margin-top": "3px"},
                    )
                    action_widget = action_sel

                status_content = pn.Column(
                    pn.pane.HTML(status_badge),
                    action_widget,
                    sizing_mode="stretch_width",
                    margin=(0, 0, 0, 0),
                )
            elif is_undecoded:
                if (meta.technique or "").lower() == "peis" or "peis" in p.name.lower():
                    status_html = "<span class='kabal-status-badge kabal-badge-amber' title='EIS/PEIS analysis not yet supported'>PEIS — not yet supported</span>"
                else:
                    status_html = "<span class='kabal-status-badge kabal-badge-amber' title='This .mpr version is not supported yet. Please export as .mpt from EC-Lab.'>⚠️ Undecoded (.mpr) — Export as .mpt</span>"
                status_content = pn.pane.HTML(status_html, sizing_mode="stretch_width")
            elif is_empty:
                status_badge = (
                    "<span class='kabal-status-badge kabal-badge-amber' "
                    "title='File contains 0 data points'>Will skip: no data</span>"
                )
                action_sel = pn.widgets.Select(
                    options=["Skip", "Import anyway"],
                    value=self._empty_file_actions.get(p.name, "Skip"),
                    width=150,
                    styles={"font-size": "0.8rem", "margin-top": "3px"},
                )

                def _make_empty_cb(fname=p.name):
                    def _cb(ev: Any) -> None:
                        self._empty_file_actions[fname] = ev.new
                        self._render_dialog_contents()

                    return _cb

                action_sel.param.watch(_make_empty_cb(), "value")
                status_content = pn.Column(
                    pn.pane.HTML(status_badge),
                    action_sel,
                    sizing_mode="stretch_width",
                    margin=(0, 0, 0, 0),
                )
            else:
                dup_info = "Canonical"
                is_batch_duplicate = False
                for g in self._groups:
                    for m in g.members:
                        if m.dataset_id == meta.dataset_id and m.is_duplicate:
                            is_batch_duplicate = True
                            dup_info = "<span class='kabal-status-badge kabal-badge-amber' title='Same measurement exists in higher-priority format (.mpr)'>Will skip: duplicate format</span>"
                            break

                if is_batch_duplicate:
                    status_html = dup_info
                elif warns:
                    tooltip = html.escape("; ".join(warns))
                    status_html = f"<span class='kabal-status-badge kabal-badge-amber' title='{tooltip}'>⚠️ {html.escape(warns[0])}</span>"
                else:
                    status_html = "<span class='kabal-status-badge kabal-badge-normal'>✓ Will import</span>"
                status_content = pn.pane.HTML(status_html, sizing_mode="stretch_width")

            # Mass status
            if is_undecoded:
                mass_label = "<span style='color: #94a3b8;'>-</span>"
            elif meta.active_mass_g is not None and meta.active_mass_g > 0:
                mass_mg = meta.active_mass_g * 1000.0
                mass_label = f"<span class='kabal-status-badge kabal-badge-amber' title='Read from file header'>{mass_mg:.3f} mg (unconfirmed)</span>"
            else:
                mass_label = "<span class='kabal-status-badge kabal-badge-red' title='Missing active mass'>Missing (Required)</span>"

            # Filename tokens (Batch and Cell ID)
            fn_meta = extract_filename_metadata(p.name)
            fn_tokens: list[str] = []
            if fn_meta.get("batch"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['batch']}</span>")
            if fn_meta.get("cell_id"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['cell_id']}</span>")
            tokens_html = " ".join(fn_tokens) if fn_tokens else "<span style='color: #94a3b8;'>-</span>"

            if p.name in matching_loops:
                loop_p, loop_idx = matching_loops[p.name]
                loop_note_html = (
                    f"<div style='font-size: 0.75rem; color: #64748b; margin-top: 2px;' title='{loop_p.name}'>"
                    f"↳ <span style='color: #0284c7; font-weight: 500;'>+ loop file:</span> {loop_p.name} ({len(loop_idx)} loops)"
                    f"</div>"
                )
            else:
                loop_note_html = ""

            file_col = pn.pane.HTML(
                f"<div style='min-width: 0;'>"
                f"<div style='max-width: 340px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 0.82rem; font-family: monospace; color: #0f172a;' title='{html.escape(p.name)}'>{html.escape(p.name)}</div>"
                f"{loop_note_html}"
                f"</div>",
                styles={"flex": "2.8", "min-width": "0"},
            )

            row = pn.Row(
                file_col,
                pn.pane.HTML(
                    f"<span style='font-size: 0.85rem;'>{tech_inst}</span>", styles={"flex": "1.3", "min-width": "0"}
                ),
                pn.pane.HTML(tokens_html, styles={"flex": "1.1", "min-width": "0"}),
                pn.pane.HTML(mass_label, styles={"flex": "1.2", "min-width": "0"}),
                pn.Column(status_content, styles={"flex": "2.0", "min-width": "0"}),
                sizing_mode="stretch_width",
                styles={
                    "border-bottom": "1px solid #f1f5f9",
                    "padding": "6px 0",
                    "gap": "10px",
                    "align-items": "center",
                },
            )
            file_rows.append(row)

        for p, loop_indices in self._loop_items:
            if p.name in matched_loop_names:
                continue
            fn_meta = extract_filename_metadata(p.name)
            fn_tokens = []
            if fn_meta.get("batch"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['batch']}</span>")
            if fn_meta.get("cell_id"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['cell_id']}</span>")
            tokens_html = " ".join(fn_tokens) if fn_tokens else "<span style='color: #94a3b8;'>-</span>"

            status_html = f"<span class='kabal-status-badge kabal-badge-normal' title='Valid loop index file with {len(loop_indices)} loop starts'>✓ Loop Helper ({len(loop_indices)} loops)</span>"

            file_col = pn.pane.HTML(
                f"<div style='min-width: 0;'>"
                f"<div style='max-width: 340px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 0.82rem; font-family: monospace; color: #0f172a;' title='{html.escape(p.name)}'>{html.escape(p.name)}</div>"
                f"</div>",
                styles={"flex": "2.8", "min-width": "0"},
            )
            row = pn.Row(
                file_col,
                pn.pane.HTML(
                    "<span style='font-size: 0.85rem;'>BioLogic · LOOP INDEX</span>",
                    styles={"flex": "1.3", "min-width": "0"},
                ),
                pn.pane.HTML(tokens_html, styles={"flex": "1.1", "min-width": "0"}),
                pn.pane.HTML("<span style='color: #94a3b8;'>-</span>", styles={"flex": "1.2", "min-width": "0"}),
                pn.Column(pn.pane.HTML(status_html), styles={"flex": "2.0", "min-width": "0"}),
                sizing_mode="stretch_width",
                styles={
                    "border-bottom": "1px solid #f1f5f9",
                    "padding": "6px 0",
                    "gap": "10px",
                    "align-items": "center",
                },
            )
            file_rows.append(row)

        for p, what in self._helper_items:
            file_rows.append(
                pn.Row(
                    pn.pane.HTML(
                        f"<div style='max-width: 340px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 0.82rem; "
                        f"font-family: monospace; color: #64748b;' title='{html.escape(p.name)}'>{html.escape(p.name)}</div>",
                        styles={"flex": "2.8", "min-width": "0"},
                    ),
                    pn.pane.HTML("<span style='font-size: 0.85rem; color: #64748b;'>EC-Lab helper</span>", styles={"flex": "1.3", "min-width": "0"}),
                    pn.pane.HTML("<span style='color: #94a3b8;'>-</span>", styles={"flex": "1.1", "min-width": "0"}),
                    pn.pane.HTML("<span style='color: #94a3b8;'>-</span>", styles={"flex": "1.2", "min-width": "0"}),
                    pn.pane.HTML(
                        f"<span class='kabal-status-badge kabal-badge-normal' title='{html.escape(what)}'>{html.escape(what[:40])}</span>",
                        styles={"flex": "2.0", "min-width": "0"},
                    ),
                    sizing_mode="stretch_width",
                    css_classes=["kabal-helper-file-row"],
                    styles={"border-bottom": "1px solid #f1f5f9", "padding": "6px 0", "gap": "10px", "align-items": "center"},
                )
            )

        for p, err in self._failed_items:
            fn_meta = extract_filename_metadata(p.name)
            fn_tokens = []
            if fn_meta.get("batch"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['batch']}</span>")
            if fn_meta.get("cell_id"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['cell_id']}</span>")
            tokens_html = " ".join(fn_tokens) if fn_tokens else "<span style='color: #94a3b8;'>-</span>"

            status_html = f"<span class='kabal-status-badge kabal-badge-red' title='{html.escape(err)}'>⚠️ {html.escape(err[:35])}</span>"

            file_col = pn.pane.HTML(
                f"<div style='min-width: 0;'>"
                f"<div style='max-width: 340px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; font-size: 0.82rem; font-family: monospace; color: #ef4444;' title='{html.escape(p.name)}'>{html.escape(p.name)}</div>"
                f"</div>",
                styles={"flex": "2.8", "min-width": "0"},
            )
            row = pn.Row(
                file_col,
                pn.pane.HTML(
                    "<span style='font-size: 0.85rem; color: #ef4444;'>Parse Error</span>",
                    styles={"flex": "1.3", "min-width": "0"},
                ),
                pn.pane.HTML(tokens_html, styles={"flex": "1.1", "min-width": "0"}),
                pn.pane.HTML("<span style='color: #94a3b8;'>-</span>", styles={"flex": "1.2", "min-width": "0"}),
                pn.Column(pn.pane.HTML(status_html), styles={"flex": "2.0", "min-width": "0"}),
                sizing_mode="stretch_width",
                styles={
                    "border-bottom": "1px solid #f1f5f9",
                    "padding": "6px 0",
                    "gap": "10px",
                    "align-items": "center",
                },
            )
            file_rows.append(row)

        files_table_container = pn.Column(
            *file_rows,
            sizing_mode="stretch_width",
            styles={
                "padding": "4px 8px 16px 8px",
                "box-sizing": "border-box",
            },
            margin=0,
        )

        files_card = pn.Card(
            files_table_container,
            title=f"Files ({len(self.candidate_paths)}) — {summary_line}",
            collapsed=True,
            header_background="#f8fafc",
            header_color="#1e293b",
            sizing_mode="stretch_width",
            margin=(0, 0, 16, 0),
            styles={"box-sizing": "border-box"},
        )
        self._files_card = files_card
        self._summary_line = summary_line

        # Region 3: Action Buttons & Progress Bar (Footer fixed at modal bottom)
        confirm_btn = pn.widgets.Button(
            name="✓ Confirm & Ingest to Project",
            button_type="success",
            width=220,
        )
        cancel_btn = pn.widgets.Button(name="Cancel", button_type="default", width=100)

        confirm_btn.on_click(self._start_background_ingest)

        def on_cancel_click(_event: Any) -> None:
            self.is_open = False
            if self.template is not None and hasattr(self.template, "close_modal"):
                self.template.close_modal()

        cancel_btn.on_click(on_cancel_click)

        self._footer_buttons = pn.Row(
            cancel_btn,
            pn.Spacer(),
            confirm_btn,
            sizing_mode="stretch_width",
            margin=0,
        )
        self._footer_progress = pn.Column(
            self._progress_bar,
            self._status_text,
            sizing_mode="stretch_width",
            margin=0,
        )
        self._progress_bar.visible = False
        self._status_text.visible = False

        self._footer_row = pn.Row(
            self._footer_buttons,
            sizing_mode="stretch_width",
            css_classes=["kabal-import-dialog-footer"],
            styles={
                "flex": "0 0 auto",
                "background": "#f8fafc",
                "padding": "12px 20px",
                "border-top": "1px solid #e2e8f0",
                "box-sizing": "border-box",
            },
            margin=0,
        )

        # Region 2 Body: The ONLY scroll container in the modal
        xrd_card = self.xrd.card()
        xps_card = self.xps.card()
        dialog_body = pn.Column(
            *group_cards,
            *([xrd_card] if xrd_card is not None else []),
            *([xps_card] if xps_card is not None else []),
            files_card,
            sizing_mode="stretch_width",
            css_classes=["kabal-import-dialog-body"],
            styles={
                "flex": "1 1 auto",
                "min-height": "0",
                "overflow-y": "auto",
                "overflow-x": "hidden",
                "padding": "16px 20px",
                "gap": "14px",
                "box-sizing": "border-box",
            },
            margin=0,
        )
        self._dialog_body = dialog_body
        self._modal_content.extend([header, dialog_body, self._footer_row])

    def _start_background_ingest(self, _event: Any) -> None:
        """Launch storage ingestion in a background thread with busy overlay."""
        self.is_importing = True
        self._progress_bar.visible = True
        self._progress_bar.value = 10
        self._status_text.visible = True
        self._status_text.object = "*Starting data ingestion...*"
        if hasattr(self, "_footer_row") and hasattr(self, "_footer_progress"):
            self._footer_row.objects = [self._footer_progress]

        n = len(self.candidate_paths)
        first = self.candidate_paths[0].name if self.candidate_paths else ""
        run_busy(self._ingest_worker, label=f"Importing 1/{n} · {first}" if first else "Importing…", delay_ms=0)

    def _ingest_worker(self) -> None:
        """Worker thread executing import via ImportService."""
        try:
            if not self.import_service:
                return

            self._report("Checking duplicates…", 0.03)

            paths_to_import: list[Path] = []
            upgraded_count = 0
            empty_skipped_filenames = {
                p.name
                for df, meta, warns, p in self._parsed_items
                if len(df) == 0
                and not (meta.header_extra and meta.header_extra.get("status") == "undecoded")
                and self._empty_file_actions.get(p.name, "Skip") == "Skip"
            }
            batch_dup_ds_ids = {m.dataset_id for g in self._groups for m in g.members if m.is_duplicate}
            batch_dup_filenames = {
                p.name for df, meta, warns, p in self._parsed_items if meta.dataset_id in batch_dup_ds_ids
            }
            xrd_paths = {it.path for it in self.xrd.items} | {it.path for it in self.xps.items}
            for p in self.candidate_paths:
                if p in xrd_paths:
                    continue  # stored below, by the XRD / XPS sections
                if p.name in empty_skipped_filenames:
                    logger.info("ImportDialog: skipping empty file with no data %s", p.name)
                    continue
                elif p.name in batch_dup_filenames:
                    logger.info("ImportDialog: skipping intra-batch duplicate file %s", p.name)
                    continue
                elif p.name in self._existing_extensions:
                    choice = self._extension_actions.get(p.name, "Update existing")
                    if choice == "Update existing":
                        matched_ext = self._existing_extensions[p.name]
                        self.import_service.replace_dataset_file(matched_ext["matched_dataset_id"], p)
                        upgraded_count += 1
                elif p.name in self._existing_duplicates:
                    choice = self._duplicate_actions.get(p.name, "Skip")
                    if choice == "Use this file as source":
                        matched_dup = self._existing_duplicates[p.name]
                        self.import_service.use_file_as_source(matched_dup)
                        upgraded_count += 1
                else:
                    paths_to_import.append(p)

            if paths_to_import:
                res = self.import_service.import_files(
                    paths_to_import,
                    skip_hash_duplicates=True,
                    skip_format_duplicates=True,
                    split_series=set(self._split_series),
                    progress=self._import_progress,
                )
            else:
                from kabal.storage.service import ImportResult

                res = ImportResult()

            self.last_xrd_scan_ids = []
            xrd_notes: list[str] = []
            if self.xrd.items:
                self._report("Storing XRD scans…", 0.88)
                x_ids, x_errors, xrd_notes = self.xrd.ingest()
                self.last_xrd_scan_ids = x_ids
                res.failed_files.extend(("XRD", e) for e in x_errors)
                res.warnings.extend(xrd_notes)
            self.last_xps_ids = []
            xps_notes: list[str] = []
            if self.xps.items:
                self._report("Storing XPS acquisitions…", 0.89)
                p_ids, p_errors, xps_notes = self.xps.ingest()
                self.last_xps_ids = p_ids
                res.failed_files.extend(("XPS", e) for e in p_errors)
                res.warnings.extend(xps_notes)

            if self.catalog:
                n_exp = len(res.imported_experiment_ids)
                for i_exp, exp_id in enumerate(res.imported_experiment_ids, start=1):
                    self._report(f"Building the experiment view {i_exp}/{n_exp}…", 0.90 + 0.09 * (i_exp - 1) / max(n_exp, 1))
                    self.catalog.rebuild_experiment_merged_dataset(exp_id)

            n_imported = len(res.imported_files)
            n_xrd_imported = len(self.last_xrd_scan_ids)
            n_updated = len(res.updated_files) + upgraded_count
            n_skipped = (
                len(
                    [
                        p
                        for p in self.candidate_paths
                        if p.name in self._existing_duplicates
                        and self._duplicate_actions.get(p.name, "Skip") != "Use this file as source"
                    ]
                )
                + len(
                    [
                        p
                        for p in self.candidate_paths
                        if p.name in self._existing_extensions
                        and self._extension_actions.get(p.name, "Update existing") == "Skip"
                    ]
                )
                + len(res.skipped_files)
            )

            if n_updated > 0:
                summary_toast = f"{n_imported} imported, {n_updated} updated, {n_skipped} skipped as duplicates"
            else:
                summary_toast = f"{n_imported} imported, {n_skipped} skipped as duplicates"
            if n_xrd_imported:
                summary_toast += f", {n_xrd_imported} XRD scan{'s' if n_xrd_imported != 1 else ''}"
            if xrd_notes:
                summary_toast += " (" + " ".join(xrd_notes) + ")"
            if self.last_xps_ids:
                n_xps_imported = len(self.last_xps_ids)
                summary_toast += f", {n_xps_imported} XPS acquisition{'s' if n_xps_imported != 1 else ''}"
            if xps_notes:
                summary_toast += " (" + " ".join(xps_notes) + ")"

            def _finish_ui() -> None:
                self.is_importing = False
                if res.failed_files:
                    self._progress_bar.value = 100
                    self._status_text.object = f"*⚠️ {summary_toast}*"
                else:
                    self._progress_bar.value = 100
                    self._status_text.object = f"*✓ {summary_toast}*"

                if self.on_import_finished:
                    self.on_import_finished(res, summary_toast)

                self._finish_modal()

            pn.state.execute(_finish_ui)
        except Exception as exc:
            err_msg = str(exc)
            logger.exception("Error in import worker thread: %s", err_msg)

            def _error_ui() -> None:
                self.is_importing = False
                self._progress_bar.value = 100
                self._status_text.object = f"*⚠️ Import error: {err_msg}*"
                if self.on_import_finished:
                    from kabal.storage.service import ImportResult

                    err_res = ImportResult(failed_files=[("import_worker", err_msg)])
                    self.on_import_finished(err_res, f"Import error: {err_msg}")
                self._finish_modal()

            pn.state.execute(_error_ui)

    def _import_progress(self, stage: str, k: int, n: int, name: str) -> None:
        """Per file: the overlay says "Importing k/N · file" (then "Saving k/N · file") and its bar moves; the dialog's own bar follows.
        Reading is the first half of the bar, saving the second (the later steps, XRD and the merged cache, finish it)."""
        total = max(n, 1)
        if stage == "read":
            text, fraction = f"Importing {k}/{n} · {name}", 0.05 + 0.45 * (k - 1) / total
        else:
            text, fraction = f"Saving {k}/{n} · {name}", 0.50 + 0.35 * (k - 1) / total
        self._report(text, fraction)

    def _report(self, text: str, fraction: float) -> None:
        """Show ``text`` and ``fraction`` (0..1) on the busy overlay and in the dialog's own bar and status line."""
        get_busy_controller().report_progress(text, fraction)
        self._update_progress(int(fraction * 100), text)

    def _update_progress(self, val: int, text: str) -> None:
        """Safely schedule UI progress updates on Panel main thread."""

        def cb() -> None:
            self._progress_bar.value = val
            self._status_text.object = f"*{text}*"

        pn.state.execute(cb)

    def _finish_modal(self) -> None:
        """Close modal and reset."""
        self.is_open = False
        if self.template is not None and hasattr(self.template, "close_modal"):
            self.template.close_modal()
        self._progress_bar.visible = False
        self._status_text.visible = False
        if hasattr(self, "_footer_row") and hasattr(self, "_footer_buttons"):
            self._footer_row.objects = [self._footer_buttons]

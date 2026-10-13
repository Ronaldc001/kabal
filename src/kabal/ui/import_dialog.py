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
import threading
import uuid
from pathlib import Path
from typing import Any

import pandas as pd
import panel as pn
import param

from kabal.core.detect import detect_file_format
from kabal.core.linking import (
    LINKING_WEIGHTS,
    ExperimentGroup,
    extract_filename_metadata,
    format_experiment_display_name,
    group_datasets_into_experiments,
)
from kabal.core.model import DatasetMetadata
from kabal.core.parsers import parse_file
from kabal.core.parsers.biologic_loop import parse_biologic_loop
from kabal.storage.catalog import CatalogManager
from kabal.storage.service import ImportService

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
        self._groups: list[ExperimentGroup] = []
        self._existing_duplicates: dict[str, dict[str, Any]] = {}
        self._duplicate_actions: dict[str, str] = {}
        self._modal_content = pn.Column(
            sizing_mode="stretch_width",
            min_height=520,
            styles={
                "min-height": "520px",
                "max-height": "82vh",
                "overflow-y": "auto",
                "padding": "10px",
            },
        )
        self._progress_bar = pn.widgets.Progress(value=0, max=100, sizing_mode="stretch_width", visible=False)
        self._status_text = pn.pane.Markdown("", visible=False)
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
        logger.info("ImportDialog: received %d file path(s)", len(file_paths))
        self.candidate_paths = [Path(p) for p in file_paths if Path(p).is_file()]
        if not self.candidate_paths:
            logger.warning("ImportDialog: 0 existing files in candidate_paths")
            return

        self._modal_content.visible = True
        self._parse_and_group_candidates()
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
            "Select or drop data files (`.mpt`, `.mpr`, `.txt`, `.csv`) from your computer."
        )

        file_input = pn.widgets.FileInput(
            accept=".mpt,.mpr,.txt,.csv",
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

    def _parse_and_group_candidates(self) -> None:
        """Sniff and parse files, then run experiment grouping & duplicate detection."""
        self._parsed_items = []
        self._loop_items = []
        self._failed_items = []
        self._existing_duplicates = {}
        self._duplicate_actions = {}
        datasets_for_linking: list[tuple[Any, DatasetMetadata]] = []

        for p in self.candidate_paths:
            fmt = detect_file_format(p)
            if fmt == "biologic_loop":
                try:
                    indices = parse_biologic_loop(p)
                    self._loop_items.append((p, indices))
                except (ValueError, OSError, RuntimeError) as e:
                    self._failed_items.append((p, str(e)))
                continue

            try:
                df, meta, warns = parse_file(p)
                self._parsed_items.append((df, meta, warns, p))

                # Check if this file is a duplicate of a dataset ALREADY in the project
                matched_dup = None
                if self.import_service:
                    matched_dup = self.import_service._find_existing_value_duplicate(df, meta, p)

                if matched_dup:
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

        # Run linking & deduplication only on new candidate datasets
        self._groups = group_datasets_into_experiments(datasets_for_linking)

    def _render_dialog_contents(self) -> None:
        """Render candidate files table, auto-linking review, and score breakdowns."""
        self._modal_content.clear()

        header = pn.Row(
            pn.pane.Markdown(f"### 📥 Import Review ({len(self.candidate_paths)} files detected)", margin=(0, 0, 10, 0)),
            pn.Spacer(),
            sizing_mode="stretch_width",
        )

        # 1. Candidate Files Summary Table
        file_rows: list[pn.viewable.Viewable] = []
        header_row = pn.Row(
            pn.pane.HTML("<b>Filename</b>", width=200),
            pn.pane.HTML("<b>Instrument / Tech</b>", width=130),
            pn.pane.HTML("<b>Batch / Cell</b>", width=110),
            pn.pane.HTML("<b>Mass Status</b>", width=140),
            pn.pane.HTML("<b>Status / Action</b>", width=280),
            sizing_mode="stretch_width",
            styles={"border-bottom": "2px solid #cbd5e1", "padding-bottom": "4px"},
        )
        file_rows.append(header_row)

        for _df, meta, warns, p in self._parsed_items:
            tech_inst = f"{meta.instrument.capitalize()} · {meta.technique.upper()}"
            is_undecoded = meta.header_extra and meta.header_extra.get("status") == "undecoded"

            # Check if this file is a duplicate of a dataset already in the project
            if p.name in self._existing_duplicates:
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
                    width=280,
                    margin=(0, 0, 0, 0),
                )
            elif is_undecoded:
                status_html = "<span class='kabal-status-badge kabal-badge-amber' title='This .mpr version is not supported yet. Please export as .mpt from EC-Lab.'>⚠️ Undecoded (.mpr) — Export as .mpt</span>"
                status_content = pn.pane.HTML(status_html, width=280)
            else:
                # Check if this dataset was marked duplicate within the current batch
                dup_info = "Canonical"
                is_batch_duplicate = False
                for g in self._groups:
                    for m in g.members:
                        if m.dataset_id == meta.dataset_id and m.is_duplicate:
                            is_batch_duplicate = True
                            dup_info = "<span style='color: #94a3b8; font-size: 0.8rem;'>Duplicate in batch (0 rows in ts)</span>"
                            break

                if is_batch_duplicate:
                    status_html = dup_info
                elif warns:
                    tooltip = html.escape("; ".join(warns))
                    status_html = f"<span class='kabal-status-badge kabal-badge-amber' title='{tooltip}'>⚠️ {html.escape(warns[0])}</span>"
                else:
                    status_html = "<span class='kabal-status-badge kabal-badge-normal'>✓ Canonical</span>"
                status_content = pn.pane.HTML(status_html, width=280)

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

            row = pn.Row(
                pn.pane.HTML(f"<span style='font-size: 0.8rem; font-family: monospace;'>{p.name}</span>", width=200),
                pn.pane.HTML(f"<span style='font-size: 0.85rem;'>{tech_inst}</span>", width=130),
                pn.pane.HTML(tokens_html, width=110),
                pn.pane.HTML(mass_label, width=140),
                status_content,
                sizing_mode="stretch_width",
                styles={"border-bottom": "1px solid #f1f5f9", "padding": "4px 0"},
            )
            file_rows.append(row)

        for p, loop_indices in self._loop_items:
            fn_meta = extract_filename_metadata(p.name)
            fn_tokens = []
            if fn_meta.get("batch"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['batch']}</span>")
            if fn_meta.get("cell_id"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['cell_id']}</span>")
            tokens_html = " ".join(fn_tokens) if fn_tokens else "<span style='color: #94a3b8;'>-</span>"

            status_html = f"<span class='kabal-status-badge kabal-badge-normal' title='Valid loop index file with {len(loop_indices)} loop starts'>✓ Loop Helper ({len(loop_indices)} loops)</span>"

            row = pn.Row(
                pn.pane.HTML(f"<span style='font-size: 0.8rem; font-family: monospace;'>{p.name}</span>", width=200),
                pn.pane.HTML("<span style='font-size: 0.85rem;'>BioLogic · LOOP INDEX</span>", width=130),
                pn.pane.HTML(tokens_html, width=110),
                pn.pane.HTML("<span style='color: #94a3b8;'>-</span>", width=140),
                pn.pane.HTML(status_html, width=280),
                sizing_mode="stretch_width",
                styles={"border-bottom": "1px solid #f1f5f9", "padding": "4px 0"},
            )
            file_rows.append(row)

        for p, err in self._failed_items:
            fn_meta = extract_filename_metadata(p.name)
            fn_tokens = []
            if fn_meta.get("batch"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['batch']}</span>")
            if fn_meta.get("cell_id"):
                fn_tokens.append(f"<span class='kabal-status-badge kabal-badge-amber'>{fn_meta['cell_id']}</span>")
            tokens_html = " ".join(fn_tokens) if fn_tokens else "<span style='color: #94a3b8;'>-</span>"

            status_html = f"<span class='kabal-status-badge kabal-badge-red' title='{html.escape(err)}'>⚠️ {html.escape(err[:35])}</span>"

            row = pn.Row(
                pn.pane.HTML(f"<span style='font-size: 0.8rem; font-family: monospace;'>{p.name}</span>", width=200),
                pn.pane.HTML("<span style='font-size: 0.85rem; color: #ef4444;'>Parse Error</span>", width=130),
                pn.pane.HTML(tokens_html, width=110),
                pn.pane.HTML("<span style='color: #94a3b8;'>-</span>", width=140),
                pn.pane.HTML(status_html, width=280),
                sizing_mode="stretch_width",
                styles={"border-bottom": "1px solid #f1f5f9", "padding": "4px 0"},
            )
            file_rows.append(row)

        table_card = pn.Card(
            *file_rows,
            title="Candidate Files Detection",
            collapsed=False,
            header_background="#f8fafc",
            header_color="#1e293b",
            sizing_mode="stretch_width",
            min_height=140,
            styles={"min-height": "140px"},
            margin=(0, 0, 15, 0),
        )

        # 2. Proposed Experiment Grouping & 7-Cue Breakdown (Correction 4)
        group_cards: list[pn.viewable.Viewable] = []

        for i, grp in enumerate(self._groups):
            clean_display_name = grp.name or format_experiment_display_name(
                batch=grp.batch,
                cell_id=grp.cell_id,
                description=grp.description,
                notebook_id=grp.notebook_id,
                fallback=grp.base_name,
            )

            is_single_file = len(grp.members) == 1

            if is_single_file:
                confidence_badge = pn.pane.HTML(
                    "<span class='kabal-status-badge kabal-badge-normal' "
                    "style='font-size: 0.9rem; padding: 4px 8px; background: #e2e8f0; color: #475569;'>"
                    "Single file</span>"
                )
                cue_breakdown_card = None
            else:
                confidence_badge = pn.pane.HTML(
                    f"<span class='kabal-status-badge kabal-badge-normal' style='font-size: 0.9rem; padding: 4px 8px;'>"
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

            # Notebook ID input for the experiment
            nb_input = pn.widgets.TextInput(
                name="Lab Notebook ID",
                value=grp.notebook_id or "",
                placeholder="Optional reference (e.g. NB-2026-P42)",
                width=240,
            )

            def on_nb_change(event: Any, g=grp) -> None:
                g.notebook_id = event.new.strip() or None

            nb_input.param.watch(on_nb_change, "value")

            # Member file tags
            member_names = [Path(m.metadata.source_filename).name for m in grp.members]
            members_summary = pn.pane.Markdown(
                f"**Members ({len(grp.members)}):** `{'`, `'.join(member_names)}`\n\n"
                f"{'*(Merged cycling dataset D0..D3 will be automatically generated)*' if grp.merged_dataset else ''}",
                styles={"font-size": "0.85rem", "color": "#475569"},
            )

            card_items = [
                pn.Row(
                    pn.pane.Markdown(f"#### Proposed Experiment: `{clean_display_name}`"),
                    pn.Spacer(),
                    confidence_badge,
                    sizing_mode="stretch_width",
                ),
                nb_input,
                members_summary,
            ]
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
            )
            group_cards.append(grp_card)

        # 3. Action Buttons & Progress Bar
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

        actions_row = pn.Row(
            cancel_btn,
            pn.Spacer(),
            confirm_btn,
            sizing_mode="stretch_width",
            margin=(15, 0, 0, 0),
        )

        self._modal_content.extend([header, table_card, *group_cards, self._progress_bar, self._status_text, actions_row])

    def _start_background_ingest(self, _event: Any) -> None:
        """Launch storage ingestion in a background thread to prevent UI freezing."""
        self.is_importing = True
        self._progress_bar.visible = True
        self._progress_bar.value = 10
        self._status_text.visible = True
        self._status_text.object = "*Starting data ingestion...*"

        thread = threading.Thread(target=self._ingest_worker, daemon=True)
        thread.start()

    def _ingest_worker(self) -> None:
        """Worker thread executing import via ImportService."""
        try:
            if not self.import_service:
                return

            self._update_progress(20, "Processing candidate files and duplicate actions...")

            paths_to_import: list[Path] = []
            upgraded_count = 0
            for p in self.candidate_paths:
                if p.name in self._existing_duplicates:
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
                )
            else:
                from kabal.storage.service import ImportResult
                res = ImportResult()

            self._update_progress(80, "Building derived merged cycling cache...")
            if self.catalog:
                for exp_id in res.imported_experiment_ids:
                    self.catalog.rebuild_experiment_merged_dataset(exp_id)

            n_imported = len(res.imported_files) + upgraded_count
            n_skipped = len([
                p for p in self.candidate_paths
                if p.name in self._existing_duplicates
                and self._duplicate_actions.get(p.name, "Skip") != "Use this file as source"
            ]) + len(res.skipped_files)

            summary_toast = f"{n_imported} imported, {n_skipped} skipped as duplicates"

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

            pn.state.execute(_error_ui)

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

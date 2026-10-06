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
                        notes=warn_msg,
                        parser_warnings=[warn_msg],
                        header_extra={"status": "undecoded", "error": str(e)},
                    )
                    df = pd.DataFrame()
                    self._parsed_items.append((df, meta, [warn_msg], p))
                    datasets_for_linking.append((df, meta))
                else:
                    self._failed_items.append((p, str(e)))
                    logger.warning("Error parsing candidate file %s: %s", p.name, e)

        # Run linking & deduplication from kabal.core.linking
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
            pn.pane.HTML("<b>Filename</b>", width=210),
            pn.pane.HTML("<b>Instrument / Tech</b>", width=140),
            pn.pane.HTML("<b>Batch / Cell</b>", width=120),
            pn.pane.HTML("<b>Mass Status</b>", width=150),
            pn.pane.HTML("<b>Status / Warnings / Notes</b>", width=240),
            sizing_mode="stretch_width",
            styles={"border-bottom": "2px solid #cbd5e1", "padding-bottom": "4px"},
        )
        file_rows.append(header_row)

        for _df, meta, warns, p in self._parsed_items:
            tech_inst = f"{meta.instrument.capitalize()} · {meta.technique.upper()}"
            is_undecoded = meta.header_extra and meta.header_extra.get("status") == "undecoded"

            # Check if this dataset was marked duplicate in one of the groups
            dup_info = "Canonical"
            is_duplicate = False
            for g in self._groups:
                for m in g.members:
                    if m.dataset_id == meta.dataset_id and m.is_duplicate:
                        is_duplicate = True
                        dup_info = "<span style='color: #94a3b8; font-size: 0.8rem;'>Duplicate (0 rows in ts)</span>"
                        break

            # Status / Notes badge
            if is_undecoded:
                status_html = "<span class='kabal-status-badge kabal-badge-amber' title='This .mpr version is not supported yet. Please export as .mpt from EC-Lab.'>⚠️ Undecoded (.mpr) — Export as .mpt</span>"
                mass_label = "<span style='color: #94a3b8;'>-</span>"
            else:
                if is_duplicate:
                    status_html = dup_info
                elif warns:
                    tooltip = html.escape("; ".join(warns))
                    status_html = f"<span class='kabal-status-badge kabal-badge-amber' title='{tooltip}'>⚠️ {html.escape(warns[0])}</span>"
                else:
                    status_html = "<span class='kabal-status-badge kabal-badge-normal'>✓ Canonical</span>"

                # Mass status
                if meta.active_mass_g is not None and meta.active_mass_g > 0:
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
                pn.pane.HTML(f"<span style='font-size: 0.8rem; font-family: monospace;'>{p.name}</span>", width=210),
                pn.pane.HTML(f"<span style='font-size: 0.85rem;'>{tech_inst}</span>", width=140),
                pn.pane.HTML(tokens_html, width=120),
                pn.pane.HTML(mass_label, width=150),
                pn.pane.HTML(status_html, width=240),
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
                pn.pane.HTML(f"<span style='font-size: 0.8rem; font-family: monospace;'>{p.name}</span>", width=210),
                pn.pane.HTML("<span style='font-size: 0.85rem;'>BioLogic · LOOP INDEX</span>", width=140),
                pn.pane.HTML(tokens_html, width=120),
                pn.pane.HTML("<span style='color: #94a3b8;'>-</span>", width=150),
                pn.pane.HTML(status_html, width=240),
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
                pn.pane.HTML(f"<span style='font-size: 0.8rem; font-family: monospace;'>{p.name}</span>", width=210),
                pn.pane.HTML("<span style='font-size: 0.85rem; color: #ef4444;'>Parse Error</span>", width=140),
                pn.pane.HTML(tokens_html, width=120),
                pn.pane.HTML("<span style='color: #94a3b8;'>-</span>", width=150),
                pn.pane.HTML(status_html, width=240),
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
            # Display name without unwanted tokens like (TiS2) (Correction 2)
            clean_display_name = format_experiment_display_name(
                batch=grp.batch,
                cell_id=grp.cell_id,
                notebook_id=grp.notebook_id,
                fallback=grp.base_name,
            )

            # Build cue breakdown: show weight × score and contribution
            cue_breakdown_rows: list[pn.viewable.Viewable] = [
                pn.pane.HTML(
                    "<b>Auto-Linking Score Breakdown (PRD Section 6.5.2):</b>",
                    styles={"margin-bottom": "6px", "font-size": "0.9rem"},
                )
            ]

            # Representative canonical member score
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
                        f"Total Composite Confidence: {grp.link_confidence:.3f} / 1.000 ({grp.link_confidence * 100.0:.0f}%)"
                        f"</div>"
                    )
                )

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

            grp_card = pn.Card(
                pn.Row(
                    pn.pane.Markdown(f"#### Proposed Experiment: `{clean_display_name}`"),
                    pn.Spacer(),
                    pn.pane.HTML(
                        f"<span class='kabal-status-badge kabal-badge-normal' style='font-size: 0.9rem; padding: 4px 8px;'>"
                        f"Confidence: {grp.link_confidence * 100.0:.0f}%</span>"
                    ),
                    sizing_mode="stretch_width",
                ),
                nb_input,
                members_summary,
                pn.Card(
                    pn.Column(*cue_breakdown_rows),
                    title="Confidence Score Breakdown",
                    collapsed=True,
                    header_background="#f8fafc",
                    sizing_mode="stretch_width",
                ),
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

            self._update_progress(30, "Storing raw file blobs & verifying duplicate hashes...")
            res = self.import_service.import_files(
                self.candidate_paths,
                skip_hash_duplicates=True,
            )

            self._update_progress(80, "Building derived merged cycling cache...")
            if self.catalog:
                for exp_id in res.imported_experiment_ids:
                    self.catalog.rebuild_experiment_merged_dataset(exp_id)

            summary_str = res.status_summary()
            if res.failed_files:
                self._update_progress(100, f"⚠️ {summary_str}")
            else:
                self._update_progress(100, f"✓ {summary_str}")

            if self.on_import_finished:
                self.on_import_finished(res)

            # Close modal on main thread
            pn.state.execute(self._finish_modal)
        except Exception as e:
            logger.exception("Error in import worker thread")
            self._update_progress(100, f"⚠️ Import error: {e}")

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

"""XRD Part 3 (2026-11-19): the "Order scans by" selector of Compare (Potential | Reaction path | Acquisition order), shown for "vs state
of charge", the cascade and the heatmap, stored in the PlotSpec and restored from it."""

from __future__ import annotations

from kabal.core import plotspec as ps
from kabal.ui.app import KabalApp
from tests.test_xrd_compare import _to_compare, app  # noqa: F401  (fixture)


def test_the_order_selector_is_offered_where_it_applies_and_travels_in_the_plotspec(app: KabalApp) -> None:  # noqa: F811
    cv = _to_compare(app, ["EXP-0001"])
    x = cv._xrd
    for plot in ("XRD cascade", "XRD vs state of charge", "XRD heatmap vs potential"):
        assert plot in cv._one_plot_selector.options, plot
        cv._one_plot_selector.value = plot
        assert x.scan_order.visible and x._sec_view.visible, plot
        assert x.scan_order.value == "path"  # 2026-11-20: a new comparison follows the reaction path (it was Potential)
    cv._one_plot_selector.value = "XRD overlay"
    assert not x.scan_order.visible
    cv._one_plot_selector.value = "XRD cascade"
    x.scan_order.value = "potential"
    spec = x.to_spec(with_provenance=False)
    assert spec.display["order"] == "potential"
    parsed = ps.parse(ps.to_dict(spec))
    assert parsed.ok, parsed.issues
    x.scan_order.value = "path"
    x.apply_spec(parsed.spec)
    assert x.scan_order.value == "potential"
    cv._one_plot_selector.value = "XRD heatmap vs potential"
    x.scan_order.value = "acquisition"
    assert x.to_spec(with_provenance=False).display["order"] == "acquisition"

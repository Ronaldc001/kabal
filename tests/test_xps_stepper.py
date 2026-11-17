"""The guided XPS workflow as variant C (2026-11-17): the stepper items (states, summaries, locks) and the residual noise band of the
fit figure, on synthetic data with known answers."""

from __future__ import annotations

import numpy as np
import pytest

from kabal.core.xps.fit import poisson_sigma
from kabal.ui.xps_guide import StepState, done_count, stepper_items
from kabal.ui.xps_plots import NOISE_BAND_NAME, build_fit_figure
from kabal.ui.xps_section import STEPS
from kabal.ui.xps_stepper import Stepper


def _state(done: tuple[bool, bool, bool, bool], warn: int | None = None) -> StepState:
    status = tuple(("⚠ problem" if i == warn else ("✓ ok" if d else "to do")) for i, d in enumerate(done))
    short = ("shift +0.75 eV", "Shirley", "3 doublets · χ²/dof 1.33", "every state named")
    return StepState(done, status, done, short)  # type: ignore[arg-type]


def test_items_without_a_sample_are_four_open_steps_with_their_titles() -> None:
    items = stepper_items(STEPS, None)
    assert [it["title"] for it in items] == ["Calibrate", "Background", "Fit", "Quantify"]
    assert [it["num"] for it in items] == ["1", "2", "3", "4"] and {it["state"] for it in items} == {"todo"}


def test_done_open_and_locked_steps_with_their_summaries() -> None:
    items = stepper_items(STEPS, _state((True, True, False, False)))
    assert [it["state"] for it in items] == ["done", "done", "todo", "locked"]
    assert [it["sub"] for it in items] == ["shift +0.75 eV", "Shirley", "3 doublets · χ²/dof 1.33", "opens after Fit"]
    assert done_count(_state((True, True, False, False))) == 2


def test_a_step_done_out_of_order_is_not_shown_done_and_a_problem_is_amber() -> None:
    # ② computes before ① is done: ② stays locked (opens after ①), so nothing counts as done
    state = _state((False, True, False, False), warn=0)
    items = stepper_items(STEPS, state)
    assert [it["state"] for it in items] == ["todo", "locked", "locked", "locked"]
    assert items[0]["warn"] and not items[1]["warn"] and items[1]["sub"] == "opens after Calibrate"
    assert done_count(state) == 0


def test_the_stepper_holds_the_step_shown_and_finds_an_item() -> None:
    st = Stepper(value=STEPS[1], items=stepper_items(STEPS, None))
    assert st.value == STEPS[1] and st.item(STEPS[2])["title"] == "Fit" and st.item("nope") is None


def test_the_residual_strip_draws_the_expected_noise_band() -> None:
    """A Gaussian on a flat level with Poisson-like noise: the band is ±2σ of ``poisson_sigma`` and about 95 % of the residuals of the
    true model fall inside it."""
    rng = np.random.default_rng(3)
    e = np.linspace(155.0, 175.0, 401)
    truth = 200.0 + 3000.0 * np.exp(-0.5 * ((e - 163.0) / 0.8) ** 2)
    raw = rng.poisson(truth).astype(float)
    sigma = poisson_sigma(raw)
    sub = raw - 200.0
    model = truth - 200.0
    fig = build_fit_figure(e, sub, [("A", model)], model, "S 2p", sigma=sigma)
    names = [t.name for t in fig.data]
    assert names == ["Data − background", "A", "Envelope", NOISE_BAND_NAME + " (upper)", NOISE_BAND_NAME, "Residual"]
    upper, lower, resid = fig.data[3], fig.data[4], fig.data[5]
    assert np.asarray(upper.y) == pytest.approx(2 * sigma) and np.asarray(lower.y) == pytest.approx(-2 * sigma)
    assert lower.fill == "tonexty" and not upper.showlegend and upper.yaxis == lower.yaxis == resid.yaxis == "y2"
    inside = np.mean(np.abs(np.asarray(resid.y)) <= 2 * sigma)
    assert 0.9 <= inside <= 0.99  # ±2σ holds about 95 % of pure noise
    # the band is wider where the intensity is higher (σ ∝ √intensity)
    assert sigma[np.argmin(np.abs(e - 163.0))] > 3 * sigma[0]


def test_no_band_without_sigma_or_without_a_fit() -> None:
    e = np.linspace(0.0, 10.0, 50)
    y = np.exp(-((e - 5.0) ** 2))
    assert NOISE_BAND_NAME not in [t.name for t in build_fit_figure(e, y, [("A", y)], y, "x").data]
    assert NOISE_BAND_NAME not in [t.name for t in build_fit_figure(e, y, [], None, "x", sigma=np.ones(50)).data]

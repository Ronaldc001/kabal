"""The window navigator shows and steps its width in the unit of the x axis (°2θ, Å, Å⁻¹); the window itself stays in °2θ."""

from __future__ import annotations

import pytest

from kabal.core.xrd.geometry import two_theta_to_d, two_theta_to_q
from kabal.core.xrd.model import Wavelength
from kabal.ui.xrd_widgets import WindowNavigator

CU = Wavelength.from_radiation("Cu", "file")
LAM = float(CU.ka1)


def _nav(axis: str, width: float | None = None) -> tuple[WindowNavigator, list[int]]:
    calls: list[int] = []
    nav = WindowNavigator(lambda: calls.append(1))
    nav.set_range(10.0, 80.0)
    nav.set_axis(axis, CU)
    if width is not None:
        nav._silent = True
        nav.width_input.value = width
        nav._silent = False
    return nav, calls


def test_two_theta_width_is_in_degrees() -> None:
    nav, calls = _nav("2theta")
    assert nav.width_input.name == "Window width (°2θ)" and nav.width == pytest.approx(10.0)
    nav._step(+1)
    assert nav.window == pytest.approx([10.0, 20.0]) and calls
    nav._step(+1)
    assert nav.window == pytest.approx([20.0, 30.0])
    nav._step(-1)
    assert nav.window == pytest.approx([10.0, 20.0])


def test_d_width_is_in_angstrom_and_steps_by_that_width() -> None:
    nav, _ = _nav("d", width=1.0)
    assert nav.width_input.name == "Window width (Å)"
    nav._step(+1)
    a, b = nav.window
    assert a == pytest.approx(10.0) and float(two_theta_to_d(a, LAM) - two_theta_to_d(b, LAM)) == pytest.approx(
        1.0, abs=1e-3
    )
    nav._step(+1)  # the next window starts where this one ended and is again 1 Å wide
    a2, b2 = nav.window
    assert a2 == pytest.approx(b, abs=1e-6) and float(
        two_theta_to_d(a2, LAM) - two_theta_to_d(b2, LAM)
    ) == pytest.approx(1.0, abs=1e-3)
    assert nav.width == pytest.approx(1.0, abs=1e-3) and "Å" in nav.label.object


def test_q_width_is_in_inverse_angstrom() -> None:
    nav, _ = _nav("Q", width=0.5)
    assert nav.width_input.name == "Window width (Å⁻¹)"
    nav._step(+1)
    a, b = nav.window
    assert float(two_theta_to_q(b, LAM) - two_theta_to_q(a, LAM)) == pytest.approx(0.5, abs=1e-3)
    nav._step(-1)  # one step back lands on the window before (clamped at the start of the data)
    assert nav.window[0] >= 10.0 and "Å⁻¹" in nav.label.object


def test_changing_the_axis_converts_the_shown_width_and_a_missing_wavelength_falls_back() -> None:
    nav, _ = _nav("2theta")
    nav._set([20.0, 30.0], notify=False)
    nav.set_axis("d", CU)
    assert nav.width == pytest.approx(float(two_theta_to_d(20.0, LAM) - two_theta_to_d(30.0, LAM)), abs=1e-3)
    nav.set_axis("2theta", CU)
    assert nav.width == pytest.approx(10.0, abs=1e-3)
    nav.set_axis("d", None)  # no wavelength: only 2θ makes sense
    assert nav.axis == "2theta" and nav.width_input.name == "Window width (°2θ)"


def test_typing_a_width_in_angstrom_resizes_the_window_from_its_left_edge() -> None:
    nav, _ = _nav("d", width=1.0)
    nav._set([20.0, 30.0], notify=False)
    nav.width_input.value = 0.5
    a, b = nav.window
    assert a == pytest.approx(20.0) and float(two_theta_to_d(a, LAM) - two_theta_to_d(b, LAM)) == pytest.approx(
        0.5, abs=1e-3
    )

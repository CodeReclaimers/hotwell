"""Optional feedwater economizer (D2): feed pumps -> economizer -> drum.

Configured by the top-level `economizer:` section. Absent section, or
`enabled: false`, is the plant without an economizer, bit for bit: nothing is
registered, and Plant.deriv executes the original drum call.

Parameters are parsed (and validated) whenever the section is present, so a
broken disabled section fails at load; unknown or missing keys raise TypeError.

Interface (the same shape the drum offers, so a later optional component can
follow it): register in __init__, finalize_design, derivatives, steady_init,
mass, envelope, state_indices, deriv_scales.
"""
from __future__ import annotations

import math
from dataclasses import dataclass, fields

from hotwell.state import StateRegistry


@dataclass(frozen=True)
class EconomizerParams:
    enabled: bool          # build the component (no default: an omitted key is an error)
    dh_sub_design: float   # [J/kg] outlet subcooling below h_f(p_design) at design
    m_eff: float           # [kg] water-equivalent thermal mass (water + metal*c_metal/c_w)
    m_water: float         # [kg] water holdup (constant; mass inventory only)

    def __post_init__(self) -> None:
        if not isinstance(self.enabled, bool):
            raise ValueError(f"economizer.enabled must be true or false, got {self.enabled!r}")
        for f in fields(self):
            if f.name == "enabled":
                continue
            v = getattr(self, f.name)
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v):
                raise ValueError(f"economizer.{f.name} must be a finite real number, got {v!r} "
                                 "(YAML: write exponents with a sign, 4.0e+4)")
        if not self.dh_sub_design > 0.0:
            raise ValueError(f"economizer.dh_sub_design must be > 0, got {self.dh_sub_design!r}")
        if not self.m_eff > 0.0:
            raise ValueError(f"economizer.m_eff must be > 0, got {self.m_eff!r}")
        if not 0.0 <= self.m_water <= self.m_eff:
            raise ValueError(f"economizer.m_water must be in [0, m_eff = {self.m_eff!r}], "
                             f"got {self.m_water!r}")

    @classmethod
    def from_config(cls, d: dict) -> EconomizerParams:
        return cls(**d)


class Economizer:
    """Single well-mixed water tank, one state: outlet specific enthalpy h_e.

        Q_eco           = phi * q_fire                         [W]
        M_eff * dh_e/dt = Q_eco - m_fw * (h_e - h_DA)          [W]
        drum receives     (q_fire - Q_eco, m_fw, h_e)

    phi is fixed at design so the steady outlet is h_e0 = h_f(p0) - dh_sub_design:
    at an equilibrium at p0, q_fire = m_fw (h_g(p0) - h_DA), so h_e* = h_e0 at
    every load and the firing at a given load is the same with or without the
    economizer. Drum + economizer conserve energy exactly for this split (the
    Q_eco terms cancel). Holdup is constant (incompressible, fixed volume): the
    outflow equals the pump flow. No ambient loss. Envelope: h_e >= h_f(p_drum)
    (a steaming economizer is outside this single-phase model).
    """

    STEAMING = "economizer steaming (outlet at saturation)"

    def __init__(self, params: EconomizerParams, reg: StateRegistry) -> None:
        self.p = params
        self.i_h = reg.register("eco.h", 1.1e6, "J/kg", 2.0e5)
        # fixed at finalize_design():
        self.h_e0 = 0.0   # design outlet enthalpy [J/kg]
        self.phi = 0.0    # share of q_fire absorbed [-]

    def finalize_design(self, p0: float, h_da: float) -> None:
        """Design outlet h_e0 = h_f(p0) - dh_sub_design and the heat share
        phi = (h_e0 - h_DA) / (h_g(p0) - h_DA)."""
        from hotwell import steam_properties as sp
        hf, hg = sp.h_f(p0), sp.h_g(p0)
        if not self.p.dh_sub_design < hf - h_da:
            raise ValueError(
                f"economizer.dh_sub_design must be < h_f(p_design) - h_DA = {hf - h_da:.6g} J/kg "
                f"(outlet above the deaerator water), got {self.p.dh_sub_design!r}")
        self.h_e0 = hf - self.p.dh_sub_design
        self.phi = (self.h_e0 - h_da) / (hg - h_da)

    def derivatives(self, y: list[float], ydot: list[float], q_fire: float, m_fw: float,
                    h_da: float) -> float:
        """Write dh_e/dt into ydot; return Q_eco [W]."""
        q_eco = self.phi * q_fire
        ydot[self.i_h] = (q_eco - m_fw * (y[self.i_h] - h_da)) / self.p.m_eff
        return q_eco

    def steady_init(self, y, m_fw: float, q_fire: float, h_da: float) -> None:
        """Equilibrium of the state equation at (m_fw, q_fire): the analytic
        guess polished by the steady-state root solve."""
        y[self.i_h] = h_da + self.phi * q_fire / m_fw

    def mass(self) -> float:
        """Water holdup [kg] (constant)."""
        return self.p.m_water

    def envelope(self, y: list[float], p_drum: float) -> str | None:
        """Pure: reads y only. p_drum from Aux (never re-solve the drum here)."""
        from hotwell import steam_properties as sp
        if y[self.i_h] >= sp.h_f(p_drum):
            return self.STEAMING
        return None

    def state_indices(self) -> list[int]:
        return [self.i_h]

    def deriv_scales(self) -> list[float]:
        return [1e2]  # J/(kg*s)

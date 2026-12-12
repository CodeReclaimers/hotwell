"""Optional feedwater economizer (D2): feed pumps -> economizer -> drum.

Configured by the top-level `economizer:` section. Absent section, or
`enabled: false`, is the plant without an economizer, bit for bit: nothing is
registered, and Plant.deriv executes the original drum call.

Parameters are parsed (and validated) whenever the section is present, so a
broken disabled section fails at load; unknown or missing keys raise TypeError.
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
    """Placeholder until the component pass (P6): only the parameters exist."""

    def __init__(self, params: EconomizerParams, reg: StateRegistry) -> None:
        raise NotImplementedError("economizer.enabled: true is not implemented yet (D2 P6)")

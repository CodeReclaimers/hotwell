#!/usr/bin/env python3
"""Steam needed by a steam-driven feed pump (PLAN-0.6, item 3). Static, no dynamics.

The drive turbine takes saturated main steam and exhausts to the deaerator. Its
efficiency is assumed, not from a data sheet; three values are shown. Shaft power is
the hydraulic power of one feed pump divided by an assumed pump efficiency.

Usage: python scripts/steam_pump_sizing.py
"""
from __future__ import annotations

from hotwell import steam_properties as sp
from hotwell.simulator import Simulator

G = 9.80665
ETA_PUMP = 0.80     # assumed


def main() -> None:
    for mw in (36, 60, 66):
        sim = Simulator(seed=0)
        sim.initialize_steady_state(mw)
        aux, da = sim.last_aux, sim.plant.deaerator
        pump = sim.cfg["pumps"]["feed"]
        q = aux.m_fw / da.rho
        head = pump["h0"] - pump["k"] * q * q          # pump at rated speed
        shaft = aux.m_fw * G * head / ETA_PUMP
        p, h_in = aux.p_drum, aux.h_g_drum
        t = sp.tsat_lowp(da.p.p_da)
        x = (sp.s_g(p) - sp.sf_t(t)) / ((sp.hg_t(t) - sp.hf_t(t)) / t)
        ideal = h_in - (sp.hf_t(t) + x * (sp.hg_t(t) - sp.hf_t(t)))
        print(f"{mw} MW: feed {aux.m_fw:.1f} kg/s, head {head:.0f} m, shaft {shaft / 1e6:.2f} MW, "
              f"ideal work {ideal / 1e3:.0f} kJ/kg, pegging now {aux.m_peg:.1f} kg/s")
        for eta in (0.4, 0.5, 0.6):
            m = shaft / (eta * ideal)
            h_out = h_in - eta * ideal
            saved = m * (h_out - da.h_fw) / (h_in - da.h_fw)
            print(f"   drive efficiency {eta:.1f}: steam {m:.2f} kg/s, replaces {saved:.2f} "
                  f"of pegging, extra main steam {m - saved:.2f} kg/s")


if __name__ == "__main__":
    main()

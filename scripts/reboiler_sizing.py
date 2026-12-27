#!/usr/bin/env python3
"""Static room for a reboiler at constant electrical load (PLAN-0.6, item 2).

Assumes the drains return to the deaerator and replace pegging steam, so at steady
state firing rises by the reboiler duty and feed flow = firing / (h_g - h_fw).
One feed pump at rated speed. No dynamics: a transient may set a lower limit.

Usage: python scripts/reboiler_sizing.py
"""
from __future__ import annotations

from hotwell import steam_properties as sp
from hotwell.simulator import Simulator

G = 9.80665


def main() -> None:
    for mw in (36, 56, 60, 66):
        sim = Simulator(seed=0)
        sim.initialize_steady_state(mw)
        aux, plant, cfg = sim.last_aux, sim.plant, sim.cfg
        da, pump = plant.deaerator, cfg["pumps"]["feed"]
        rho, dh = da.rho, aux.h_g_drum - da.h_fw
        q_max = cfg["firing"]["eta_comb"] * cfg["firing"]["q_fuel_max"]
        assert abs(aux.q_fire / dh - aux.m_fw) < 1e-3 * aux.m_fw, "feed = firing / dh"

        def excess(m, plant=plant, aux=aux, da=da, pump=pump, rho=rho):
            """Flow the wide-open feed valve would pass at feed flow m, minus m."""
            q = m / rho
            head = pump["h0"] - (pump["k"] + pump["k_suction"]) * q * q
            dp = (da.p.p_da + rho * G * (plant.z_da + da.p.level_nominal + head)
                  - aux.p_drum - rho * G * plant.z_drum_inlet - plant.k_line_feed * q * q)
            return plant.cv_frv * max(dp, 0.0) ** 0.5 - m

        lo, hi = 1.0, 200.0
        for _ in range(60):
            mid = 0.5 * (lo + hi)
            lo, hi = (mid, hi) if excess(mid) > 0.0 else (lo, mid)
        print(f"{mw} MW: firing {aux.q_fire / 1e6:.1f} of {q_max / 1e6:.1f} MW, "
              f"room {(q_max - aux.q_fire) / 1e6:.1f} MW; feed {aux.m_fw:.1f} kg/s, "
              f"valve wide open {lo:.1f}, room {(lo - aux.m_fw) * dh / 1e6:.1f} MW")

    hg = aux.h_g_drum
    print("drains, saturated (temperature fit | drum pressure fit, out of its range):")
    for p in (0.4e6, 0.6e6, 1.0e6):
        t = sp.tsat_lowp(p)
        hd = sp.hf_t(t)
        print(f"  {p / 1e6:.1f} MPa, {t - 273.15:.0f} C: h {hd / 1e3:.0f} | "
              f"{sp.h_f(p) / 1e3:.0f} kJ/kg; main steam {1e6 / (hg - hd):.3f} kg/s per MW")


if __name__ == "__main__":
    main()

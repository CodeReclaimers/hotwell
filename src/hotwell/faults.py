"""Hidden physical faults (0.4.0, plan M5).

Each fault is a scenario event that sets a multiplicative factor (or a stuck
flag) in `Discrete`. Like every discrete quantity it is frozen during the RK4
stages and changes only at step boundaries. With optional `ramp_s`, a factor
moves linearly from its current value to the target over round(ramp_s/dt)
steps with an exact endpoint, the same rule as load ramps. All factors
default to 1.0, and x * 1.0 is exact in IEEE arithmetic, so a zero-magnitude
fault is bit-identical to no fault.

Events (params; effect):
  pump_degrade       target cp1|cp2|fp1|fp2, head_factor > 0; shutoff head H0*f
  valve_degrade      target frv|lcv|makeup_valve, cv_factor > 0; valve Cv*f
  actuator_stuck     target fw_valve|throttle|firing|da_lcv|makeup_valve, optional
                     t_end; frozen
  tube_leak          m_dot_design >= 0 [kg/s at design drum pressure] (0.4.0 M5b);
                     saturated liquid lost from the drum water space
  actuator_slow      target fw_valve|throttle|firing, rate_factor > 0; slew limit * f
  firing_degrade     eta_factor > 0; combustion efficiency * f
  condenser_fouling  slope_factor > 0; load-dependent p_cond term * f
Optional equipment (refused by a plant without it):
  solar_degrade          output_factor > 0; solar field output * f, sunlight unchanged
  battery_power_loss     power_factor > 0; greatest battery power * f
  battery_capacity_loss  capacity_factor > 0; energy the battery holds * f. The charge
                         reading (a fraction) does not jump; it then moves 1/f as fast
  trip_battery           optional reason; the battery disconnects at once (not a factor
                         fault: handled by the Simulator like trip_pump)
  reboiler_fouling       ua_factor > 0; heat transfer surface * f
  reboiler_drain_restriction  cv_factor > 0; drain valve Cv * f
  reboiler_tube_leak     m_dot_design >= 0 [kg/s at full duty]; plant water lost into
                         the customer's side
  heat_demand_change     demand_factor >= 0; the customer takes f of what the weather
                         asks for
  trip_reboiler          optional reason; its steam supply shuts at once
  actuator_stuck         target reboiler_valve
  steam_pump_wear        eta_factor > 0; work per kg of steam in the FP-2 drive * f
  actuator_stuck         target fp2_valve
All factor faults take optional ramp_s.

A stuck actuator's position stays where it was; the controller's output keeps
moving (in `Simulator.control`, i.e. the panel's loop readout), and that
divergence is the operator's clue. The position instrument is truthful. The
DA level-control valve and the makeup valve have no actuator state (their
position IS the controller command), so sticking them holds the command value.
Trip slams (MFT on firing, turbine trip on throttle) still act; they model the
separate trip valves (D12).
"""
from __future__ import annotations

from dataclasses import dataclass

#: event type -> (Discrete attribute, allowed targets or None, factor param name)
FACTOR_FAULTS: dict[str, tuple[str, tuple[str, ...] | None, str]] = {
    "pump_degrade": ("head_factor", ("cp1", "cp2", "fp1", "fp2"), "head_factor"),
    "valve_degrade": ("cv_factor", ("frv", "lcv", "makeup_valve"), "cv_factor"),
    "actuator_slow": ("rate_factor", ("fw_valve", "throttle", "firing"), "rate_factor"),
    "firing_degrade": ("eta_factor", None, "eta_factor"),
    "condenser_fouling": ("fouling_factor", None, "slope_factor"),
    "tube_leak": ("leak_design", None, "m_dot_design"),     # 0.4.0 M5b; >= 0 allowed
    # optional equipment (OPTIONAL_FAULTS)
    "solar_degrade": ("solar_factor", None, "output_factor"),
    "battery_power_loss": ("battery_power_factor", None, "power_factor"),
    "battery_capacity_loss": ("battery_capacity_factor", None, "capacity_factor"),
    "reboiler_fouling": ("reboiler_ua_factor", None, "ua_factor"),
    "reboiler_drain_restriction": ("reboiler_drain_factor", None, "cv_factor"),
    "reboiler_tube_leak": ("reboiler_leak", None, "m_dot_design"),
    "heat_demand_change": ("heat_demand_factor", None, "demand_factor"),
    "steam_pump_wear": ("drive_eta_factor", None, "eta_factor"),
}
#: events that need optional equipment -> its config section
OPTIONAL_FAULTS = {"solar_degrade": "solar", "battery_power_loss": "battery",
                   "battery_capacity_loss": "battery", "trip_battery": "battery",
                   "cloud": "solar",
                   "reboiler_fouling": "reboiler", "reboiler_drain_restriction": "reboiler",
                   "reboiler_tube_leak": "reboiler", "heat_demand_change": "reboiler",
                   "trip_reboiler": "reboiler", "steam_pump_wear": "steam_pump"}
STUCK_TARGETS = ("fw_valve", "throttle", "firing", "da_lcv", "makeup_valve", "reboiler_valve",
                 "fp2_valve")
#: stuck targets that need optional equipment -> its config section
OPTIONAL_STUCK = {"reboiler_valve": "reboiler", "fp2_valve": "steam_pump"}
#: factor faults whose factor may be zero
MAY_BE_ZERO = ("tube_leak", "reboiler_tube_leak", "heat_demand_change")
#: direct-command valves: sticking holds the command (no position state)
DIRECT_VALVES = ("da_lcv", "makeup_valve")
PLANT_FAULT_TYPES = frozenset(FACTOR_FAULTS) | {"actuator_stuck"}


def check_plant_fault(scenario: str, etype: str, p: dict) -> None:
    """Load-time validation (raises ValueError)."""
    where = f"{scenario}: {etype}"
    if etype == "actuator_stuck":
        if p.get("target") not in STUCK_TARGETS:
            raise ValueError(f"{where}: target must be one of {STUCK_TARGETS}, "
                             f"got {p.get('target')!r}")
        return
    _attr, targets, pname = FACTOR_FAULTS[etype]
    if targets is not None and p.get("target") not in targets:
        raise ValueError(f"{where}: target must be one of {targets}, got {p.get('target')!r}")
    if pname not in p:
        raise ValueError(f"{where}: missing {pname!r}")
    if etype in MAY_BE_ZERO:
        if not float(p[pname]) >= 0.0:
            raise ValueError(f"{where}: {pname} must be >= 0, got {p[pname]}")
    elif not float(p[pname]) > 0.0:
        raise ValueError(f"{where}: {pname} must be > 0, got {p[pname]}")
    if float(p.get("ramp_s", 0.0)) < 0.0:
        raise ValueError(f"{where}: ramp_s must be >= 0")


@dataclass
class _Ramp:
    attr: str
    key: str | None
    v_start: float
    v_end: float
    k: int
    n: int


class FaultDriver:
    """Applies plant-fault events to `Discrete` and advances their ramps."""

    def __init__(self, disc, dt: float) -> None:
        self.disc = disc
        self.dt = dt
        self.ramps: dict[tuple[str, str | None], _Ramp] = {}
        self._unstick: dict[str, float] = {}   # target -> t_end

    def _get(self, attr: str, key: str | None) -> float:
        v = getattr(self.disc, attr)
        return v[key] if key is not None else v

    def _set(self, attr: str, key: str | None, value: float) -> None:
        if key is None:
            setattr(self.disc, attr, value)
        else:
            getattr(self.disc, attr)[key] = value

    def apply(self, etype: str, p: dict, t: float, held: dict[str, float]) -> None:
        """Apply one event at step-start time t. `held` maps each direct-command
        valve to its current command (held if that valve sticks)."""
        if etype == "actuator_stuck":
            tgt = p["target"]
            self.disc.stuck[tgt] = held[tgt] if tgt in DIRECT_VALVES else 0.0
            if "t_end" in p:
                self._unstick[tgt] = float(p["t_end"])
            return
        attr, _targets, pname = FACTOR_FAULTS[etype]
        key = p.get("target") if _targets is not None else None
        target = float(p[pname])
        ramp_s = float(p.get("ramp_s", 0.0))
        self.ramps.pop((attr, key), None)
        if ramp_s <= 0.0:
            self._set(attr, key, target)
        else:
            n = max(1, int(round(ramp_s / self.dt)))
            self.ramps[(attr, key)] = _Ramp(attr, key, self._get(attr, key), target, 0, n)

    def advance(self, t: float) -> None:
        """Once per step: release expired stuck actuators, move ramps one step."""
        for tgt, t_end in list(self._unstick.items()):
            if t >= t_end - 1e-9:
                self.disc.stuck.pop(tgt, None)
                del self._unstick[tgt]
        for k in list(self.ramps):
            r = self.ramps[k]
            r.k += 1
            if r.k >= r.n:
                self._set(r.attr, r.key, r.v_end)
                del self.ramps[k]
            else:
                self._set(r.attr, r.key, r.v_start + (r.v_end - r.v_start) * (r.k / r.n))

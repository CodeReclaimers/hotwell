"""Step loop: RK4 integration, strict step sequencing, events, steady-state init.

Step sequence (plan section 3.2, strict order):
  1. apply scenario events + submitted actions (validated; invalid recorded)
  2. controllers (previous step's sensed obs)  3. RK4 with discrete+commands
  frozen  4. event layer (protection on this step's sensed values)  5. sensors
  6. historian/audit.  Internally the sensing pipeline runs once, immediately
  before the event layer, so protection consumes sensed values (HANDOFF D11).

Determinism: all randomness comes from `self.streams`, a `hotwell.rng.StreamBank`
of named, independent generators seeded from the run seed (0.4.0; see that
module for the append-only stream-ID contract). A per-step SHA-256 over the
state vector provides the T5 trajectory hash; a second one over the returned
observations is `observation_hash`.
"""
from __future__ import annotations

import copy
import hashlib
from collections.abc import Iterable
from dataclasses import replace

import numpy as np
from scipy.optimize import brentq, root

from hotwell import data
from hotwell.actions import OPTIONAL_SECTION, check_schema
from hotwell.audit import AuditAccumulator, AuditReport
from hotwell.components.battery import Battery, BatteryController
from hotwell.components.loads import LoadDriver
from hotwell.components.pumps import (
    MODE_RUNNING,
    MODE_STARTING,
    MODE_STOPPED,
    MODE_TRIPPED,
)
from hotwell.components.solar import SolarField
from hotwell.control.loops import Commands, ControlSystem, GovernorParams
from hotwell.control.pid import PIParams
from hotwell.control.reboiler import LimiterParams, ReboilerController, heat_demand
from hotwell.control.steam_pump import SpeedController
from hotwell.faults import OPTIONAL_FAULTS, OPTIONAL_STUCK, PLANT_FAULT_TYPES, FaultDriver
from hotwell.historian import Historian
from hotwell.local import LocalIndicators, LocalReading
from hotwell.plant import PUMP_NAMES, Aux, Discrete, Plant, load_config
from hotwell.protection.interlocks import FiredAction, ProtectionEngine
from hotwell.protection.tables import load_protection_table
from hotwell.rng import StreamBank
from hotwell.scenario import (
    Scenario,
    ScenarioEvent,
    check_daily_load_events,
    check_event,
    load_scenario,
)
from hotwell.sensors import (
    Observation,
    RejectedAction,
    SensorBank,
    SensorFault,
    observation_bytes,
    observation_spec,
)

DT = 0.05  # s — fixed step, locked decision
TWO_PI = 6.283185307179586

_MODE_CODE = {MODE_STOPPED: 0.0, MODE_STARTING: 0.5, MODE_RUNNING: 1.0,
              MODE_TRIPPED: -1.0}


def _pi_params(d: dict) -> PIParams:
    return PIParams(kp=d["kp"], ki=d["ki"], lo=d["lo"], hi=d["hi"],
                    t_track=d["t_track"], anti_windup=d.get("anti_windup", "backcalc"))


class Simulator:
    """Owns plant, controllers, protection, discrete state, sensors, audit,
    historian, scenario, and the clock."""

    def __init__(self, config: dict | data.Resource | None = None,
                 scenario: Scenario | None = None,
                 seed: int | None = None,
                 protection_path: data.Resource | None = None) -> None:
        cfg = config if isinstance(config, dict) else load_config(config)
        self.cfg = cfg
        self.plant = Plant(cfg)
        if seed is None:
            seed = scenario.seed if scenario is not None else 0
        self.seed = seed
        #: Unused. Kept for backward compatibility with 0.3.0 consumers; new
        #: randomness must come from `self.streams` (0.4.0, plan M1).
        self.rng = np.random.default_rng(seed)
        self.streams = StreamBank(seed)
        self.dt = DT
        self.tick = 0   # steps taken; time is tick * dt, never an accumulated sum
        self.t = 0.0
        self.y = self.plant.registry.initial_vector()
        self.disc = Discrete()
        #: optional equipment this plant has, by config section
        self.options = {n for n, p in (("solar", self.plant.solar_params),
                                       ("battery", self.plant.battery_params),
                                       ("reboiler", self.plant.reboiler),
                                       ("steam_pump", self.plant.steam_drive))
                        if p is not None}
        table = load_protection_table(protection_path, options=self.options)
        # separate transmitters: one per protection-channel condition, and the
        # speed pickup the governor reads
        separate = {c.signal for c in table.conditions if c.channel == "protection"}
        self.sensors = SensorBank(
            cfg.get("sensors", {}).get("noise"), self.streams, DT,
            protected=tuple(sorted(separate | {"frequency"})),
            spec=observation_spec(cfg))
        for ev in scenario.events if scenario is not None else ():
            self._check_plant_has(scenario.name, ev)
        self.solar = (SolarField(self.plant.solar_params, self.streams, DT)
                      if self.plant.solar_params is not None else None)
        self.solar_limit = float("inf")   # operator's limit [W]
        self.battery: Battery | None = None
        self.battery_ctl: BatteryController | None = None
        if self.plant.battery_params is not None:
            self.battery = Battery(self.plant.battery_params, DT)
            self.battery_ctl = BatteryController(self.plant.battery_params, DT)
        self.start_hour = scenario.start_hour if scenario is not None else 0.0
        self.load_driver = LoadDriver(self.plant.loads,
                                      cfg["loads"].get("noise"), self.streams, DT)
        self.fault_driver = FaultDriver(self.disc, DT)
        self.local = LocalIndicators(cfg.get("local_indicators"), self.streams)
        self.audit_acc = AuditAccumulator()
        self.engine = ProtectionEngine(table)
        #: 0.4.1: reason the run ended at a model-envelope exit, else None
        self.envelope_exit: str | None = None
        self._truth: dict[str, float] = {}
        self.scenario = scenario
        self._event_idx = 0
        self.rejected: list[RejectedAction] = []
        self.historian: Historian | None = None
        self._hash = hashlib.sha256()
        self._obs_hash = hashlib.sha256()  # 0.4.0: over every returned observation

        c = cfg["control"]
        rp = self.plant.turbine.rp
        three_element = bool(c["drum_level"].get("three_element", False))
        te = c.get("drum_level_3e", {})
        self.control = ControlSystem(
            gov=GovernorParams(droop=c["governor"]["droop"],
                               p_rated=cfg["design"]["p_rated"],
                               f0=rp.f0,
                               x_rated=self.plant.turbine.tp.x_rated),
            level_pi=_pi_params(c["drum_level"]), level_sp=0.0,
            pressure_pi=_pi_params(c["drum_pressure"]),
            pressure_sp=cfg["design"]["p_drum"],
            da_pi=_pi_params(c["da_level"]), da_sp=0.0,
            three_element=three_element,
            te_trim=_pi_params(te["trim"]) if three_element else None,
            te_flow=_pi_params(te["flow"]) if three_element else None,
            hw_pi=_pi_params(c["hotwell_level"]),
            hw_sp=float(c["hotwell_level"]["setpoint"]),
            spill_pi=_pi_params(c["hotwell_spill"]),
            spill_sp=float(c["hotwell_spill"]["setpoint"]),
        )
        rb = self.plant.reboiler
        if rb is not None:
            self.control.reboiler = ReboilerController(
                _pi_params(c["reboiler_pressure"]), rb.p.p_heat,
                _pi_params(c["reboiler_level"]), rb.p.level_nominal,
                LimiterParams(**c["reboiler_limiter"]),
                rb.k_v, rb.h_in_design)
        elif scenario is not None and scenario.daily_outdoor:
            raise ValueError(f"{scenario.name}: daily_outdoor: this plant has no reboiler")
        if self.plant.steam_drive is not None:
            self.control.fp2 = SpeedController(_pi_params(c["fp2_speed"]),
                                               float(c["fp2_speed_target"]),
                                               float(c["fp2_speed_ramp"]))
        self.outdoor = 0.0   # outdoor temperature [K], set at initialisation
        self.commands = Commands(0.55, 0.85, 0.8, 0.6)
        self.last_obs: Observation | None = None
        self.last_aux: Aux | None = None

    @classmethod
    def from_scenario(cls, scenario_path: data.Resource,
                      config: dict | data.Resource | None = None) -> Simulator:
        sc = load_scenario(scenario_path)
        sim = cls(config, scenario=sc)
        sim.initialize_steady_state(sc.load_mw)
        return sim

    def _check_plant_has(self, scenario: str, ev: ScenarioEvent) -> None:
        """Refuse an event for an instrument or equipment this plant lacks."""
        if ev.type == "sensor_fault" and ev.params["target"] not in self.sensors.spec:
            raise ValueError(f"{scenario}: sensor_fault: this plant has no "
                             f"instrument {ev.params['target']!r}")
        section = (OPTIONAL_STUCK.get(ev.params["target"]) if ev.type == "actuator_stuck"
                   else OPTIONAL_FAULTS.get(ev.type))
        if section is not None and section not in self.options:
            raise ValueError(f"{scenario}: {ev.type}: this plant has no {section}")

    # ------------------------------------------------------------- actions

    def _reject(self, key: str, value, reason: str) -> None:
        self.rejected.append(RejectedAction(self.t, {key: value}, reason))

    @property
    def clock_hour(self) -> float:
        """Clock time [h], 0 to 24."""
        return (self.start_hour + self.t / 3600.0) % 24.0

    def _weather(self, t: float) -> None:
        """Outdoor temperature and the heat demand it sets, at time t [s]."""
        rp, sc = self.plant.reboiler.p, self.scenario
        self.outdoor = (sc.outdoor_at(self.start_hour + t / 3600.0)
                        if sc is not None and sc.daily_outdoor else rp.t_outdoor)
        self.disc.q_heat_demand = self.disc.heat_demand_factor * heat_demand(
            self.outdoor, rp.t_balance, rp.t_coldest, rp.q_design)

    def apply_actions(self, actions: dict) -> None:
        """Validate and apply an action dict (invalid entries recorded)."""
        for key, value in actions.items():
            reason = check_schema(key, value)
            section = OPTIONAL_SECTION.get(key)
            if reason is None and section is not None and section not in self.options:
                reason = f"unknown action key: {key} (this plant has no {section})"
            if reason is not None:
                self._reject(key, value, reason)
                continue
            self._apply_one(key, value)

    def _apply_one(self, key: str, value) -> None:
        disc = self.disc
        ctl = self.control
        if key.endswith(".start") or key.endswith(".stop"):
            pump, verb = key.split(".")
            mode = disc.pump_modes[pump]
            if verb == "start":
                if mode != MODE_STOPPED:
                    self._reject(key, value, f"{pump} is {mode}, not stopped")
                elif pump in disc.start_inhibited:
                    self._reject(key, value, f"{pump} start inhibited")
                elif not disc.breaker_closed and not self._by_steam(pump):
                    self._reject(key, value, "bus deenergized")
                elif self._by_steam(pump) and (latched := [
                        c.id for c in self.engine.table.conditions
                        if c.target == pump and self.engine.states[c.id].latched]):
                    self._reject(key, value, f"trip latched: {', '.join(latched)}")
                elif value:
                    disc.pump_modes[pump] = MODE_STARTING
            else:
                if mode not in (MODE_STARTING, MODE_RUNNING):
                    self._reject(key, value, f"{pump} is {mode}, not running")
                elif value:
                    disc.pump_modes[pump] = MODE_STOPPED
        elif key == "governor.load_ref_mw":
            ctl.load_ref = float(value) * 1e6
        elif key == "loads.nonvital.connect":
            if not disc.breaker_closed:
                self._reject(key, value, "bus deenergized")
            else:
                disc.nonvital_connected = bool(value)
        elif key == "solar.limit_mw":
            self.solar_limit = float(value) * 1e6
        elif key == "solar.connect":
            if not disc.breaker_closed:
                self._reject(key, value, "bus deenergized")
            else:
                disc.solar_connected = value
        elif key == "loop.battery.mode":
            v = self.last_obs.values
            self.battery_ctl.set_mode(value, v["mw_out"], v["battery_power"])
        elif key == "battery.gen_target_mw":
            self.battery_ctl.target = float(value) * 1e6
        elif key == "battery.power_mw":
            if self.battery_ctl.mode != "manual":
                self._reject(key, value, "battery loop in auto")
            else:
                self.battery_ctl.manual = float(value) * 1e6
        elif key == "battery.connect":
            if not disc.breaker_closed:
                self._reject(key, value, "bus deenergized")
            else:
                if value and not disc.battery_connected:
                    self.battery_ctl.connected(self.last_obs.values["mw_out"])
                disc.battery_connected = value
        elif key == "reboiler.open":
            latched = [c.id for c in self.engine.table.conditions
                       if "trip_reboiler" in c.actions and self.engine.states[c.id].latched]
            if not value:
                self.disc.reboiler_open = False
            elif not disc.breaker_closed:
                self._reject(key, value, "bus deenergized")
            elif latched:
                self._reject(key, value, f"trip latched: {', '.join(latched)}")
            else:
                disc.reboiler_open = True
        elif key == "reboiler.heat_limit_mw":
            ctl.reboiler.heat_limit = float(value) * 1e6
        elif key == "reboiler_valve.manual_cmd":
            self._manual_cmd("reboiler_pressure", key, value)
        elif key == "reboiler_drain.manual_cmd":
            self._manual_cmd("reboiler_level", key, value)
        elif key == "fp2.speed":
            ctl.fp2.target = float(value)
        elif key == "fp2_valve.manual_cmd":
            self._manual_cmd("fp2_speed", key, value)
        elif key.startswith("loop."):
            ctl.loop(key.split(".")[1]).mode = value
        elif key == "fw_valve.manual_cmd":
            self._manual_cmd("drum_level", key, value)
        elif key == "firing.manual_cmd":
            if disc.mft:
                self._reject(key, value, "MFT latched")
            else:
                self._manual_cmd("drum_pressure", key, value)
        elif key == "da_lcv.manual_cmd":
            self._manual_cmd("da_level", key, value)
        elif key == "makeup_valve.manual_cmd":
            self._manual_cmd("hotwell_level", key, value)
        elif key == "spill_valve.manual_cmd":
            self._manual_cmd("hotwell_spill", key, value)
        elif key == "alarm.ack":
            if not self.engine.acknowledge(value):
                self._reject(key, value, f"no active alarm {value!r}")
        elif key == "trips.reset":
            if value:
                self._do_reset()
        elif key == "trips.manual_mft":
            self._manual_trip(key, value, "MANUAL_MFT", "mft")
        elif key == "trips.manual_turbine":
            self._manual_trip(key, value, "MANUAL_TURBINE_TRIP", "turbine_trip")

    def _manual_trip(self, key: str, value, label: str, which: str) -> None:
        """Operator manual-trip pushbutton (0.2.0). Effect is identical to the
        protective action of the same name — the same `_do_*` method runs — and
        the first-out record carries the MANUAL_* label so the panel can show
        that the operator, not the protection table, initiated the trip.

        Manual trips carry no engine latch, so `trips.reset` clears them once
        the plant permits (same convention as scenario-injected pump trips, D14).
        """
        if not value:
            return  # pushbutton not pressed; releasing it is not an action
        if which == "mft":
            if self.disc.mft:
                self._reject(key, value, "MFT already latched")
                return
            self.engine.record_external_trip(self.t, label)
            self._do_mft()
        else:
            if self.disc.turbine_trip:
                self._reject(key, value, "turbine already tripped")
                return
            self.engine.record_external_trip(self.t, label)
            self._do_turbine_trip()

    def _manual_cmd(self, loop: str, key: str, value: float) -> None:
        pi = self.control.loop(loop)
        if pi.mode != "manual":
            self._reject(key, value, f"{loop} loop in auto")
        else:
            pi.manual_cmd = float(value)

    def _do_reset(self) -> None:
        assert self.last_obs is not None
        self.engine.reset(self.t, self.last_obs.values, self._channels())
        latched = [c for c in self.engine.table.conditions
                   if self.engine.states[c.id].latched]
        # A plant running on its steam-driven pump alone has no power to restart: a dead
        # bus stays dead. (Without that pump the run has ended by then.)
        dead = not self.disc.breaker_closed and self.plant.steam_drive is not None
        self.disc.mft = dead or any("mft" in c.actions for c in latched)
        self.disc.turbine_trip = dead or any("turbine_trip" in c.actions for c in latched)
        if not self.disc.turbine_trip:
            self.disc.breaker_closed = True
        for p in PUMP_NAMES:
            still = any(c.target == p and "trip_pump" in c.actions for c in latched)
            if self.disc.pump_modes[p] == MODE_TRIPPED and not still:
                self.disc.pump_modes[p] = MODE_STOPPED

    # ------------------------------------------------------- scenario events

    def _apply_scenario_events(self) -> None:
        sc = self.scenario
        if sc is None:
            return
        while self._event_idx < len(sc.events) and \
                sc.events[self._event_idx].t <= self.t + 1e-9:
            ev = sc.events[self._event_idx]
            self._event_idx += 1
            p = ev.params
            if ev.type == "trip_pump":
                self._trip_pump(p["target"], p.get("reason", "scenario"))
            elif ev.type == "inhibit_start":
                self.disc.start_inhibited.add(p["target"])
            elif ev.type == "sensor_fault":
                self.sensors.faults[p["target"]] = SensorFault(
                    kind=p["kind"], bias=float(p.get("bias", 0.0)),
                    t_start=ev.t, t_end=float(p.get("t_end", np.inf)),
                    rate=float(p.get("rate", 0.0)),
                    max_bias=float(p.get("max_bias", np.inf)),
                    tau_s=float(p.get("tau_s", 0.0)),
                    factor=float(p.get("factor", 1.0)))
            elif ev.type == "set_air_ingress":
                self.disc.air_ingress = float(p["value"])
            elif ev.type == "set_load":
                self.load_driver.set_load(p["target"], float(p["p0"]),
                                          float(p.get("ramp_s", 0.0)))
            elif ev.type == "trip_battery":
                self._trip_battery(p.get("reason", "scenario"))
            elif ev.type == "trip_reboiler":
                self._trip_reboiler(p.get("reason", "scenario"))
            elif ev.type == "cloud":
                self.solar.add_cloud(float(p["depth"]), float(p["ramp_s"]),
                                     float(p["duration_s"]))
            elif ev.type == "action":
                self.apply_actions(p["command"])
            elif ev.type in PLANT_FAULT_TYPES:
                self.fault_driver.apply(ev.type, p, self.t,
                                        {"da_lcv": self.commands.lcv_x,
                                         "makeup_valve": self.commands.mu_x})

    def _trip_battery(self, reason: str) -> None:
        if self.disc.battery_connected:
            self.battery.trip()
            self.disc.p_battery = 0.0
            self.disc.battery_connected = False
            self.engine.record_external_trip(self.t, f"BATTERY_TRIP:{reason}")

    def _trip_reboiler(self, reason: str) -> None:
        """Its supply trip valve shuts at once; the control valve then closes at its
        own speed (unless stuck)."""
        if self.disc.reboiler_open:
            self.disc.reboiler_open = False
            self.engine.record_external_trip(self.t, f"REBOILER_TRIP:{reason}")

    def _by_steam(self, pump: str) -> bool:
        """Driven by steam: needs no bus."""
        return pump == "fp2" and self.plant.steam_drive is not None

    def _trip_pump(self, pump: str, reason: str) -> None:
        if self.disc.pump_modes[pump] in (MODE_STARTING, MODE_RUNNING):
            self.disc.pump_modes[pump] = MODE_TRIPPED
            self.disc.pump_trip_reason[pump] = reason
            self.engine.record_external_trip(self.t, f"{pump.upper()}_TRIP:{reason}")

    # ---------------------------------------------------------------- stepping

    def _rk4(self) -> tuple[np.ndarray, Aux]:
        """One RK4 step with commands/discrete frozen; returns new y and the
        aux recomputed at the accepted state (for sensing/audit)."""
        f = self.plant.deriv
        y, dt, cmds, disc = self.y, self.dt, self.commands, self.disc
        k1, _ = f(y, cmds, disc, False)
        k2, _ = f(y + 0.5 * dt * k1, cmds, disc, False)
        k3, _ = f(y + 0.5 * dt * k2, cmds, disc, False)
        k4, _ = f(y + dt * k3, cmds, disc, False)
        y_new = y + (dt / 6.0) * (k1 + 2.0 * k2 + 2.0 * k3 + k4)
        _, aux = f(y_new, cmds, disc)
        return y_new, aux

    def _do_mft(self) -> None:
        """Master fuel trip: latch + fuel trip valve slams shut (D12).

        The single implementation behind both the protective action and the
        operator's manual pushbutton, so the two are identical by construction.
        """
        self.disc.mft = True
        self.y[self.plant.firing.i_x] = 0.0

    def _do_turbine_trip(self) -> None:
        """Turbine trip: throttle slams, generator breaker opens, and the dead
        bus drops every motor contactor (D10/D12): the four pumps, and the
        fuel pump and furnace fans, so the furnace trips too (first-out label
        MFT:bus_dead). Shared with the manual pushbutton exactly as _do_mft is."""
        self.disc.turbine_trip = True
        self.y[self.plant.throttle.i_x] = 0.0
        self.disc.breaker_closed = False
        if self.solar is not None:        # no bus for the inverter to follow
            self.solar.trip()
            self.disc.p_solar = 0.0
            self.disc.solar_connected = False
        if self.battery is not None:
            self.battery.trip()
            self.disc.p_battery = 0.0
            self.disc.battery_connected = False
        if self.plant.reboiler is not None:
            self._trip_reboiler("bus_dead")
        for p in PUMP_NAMES:
            if not self._by_steam(p):
                self._trip_pump(p, "bus_dead")
        if not self.disc.mft:
            self.engine.record_external_trip(self.t, "MFT:bus_dead")
            self._do_mft()

    def _apply_protective_actions(self, fired: list[FiredAction]) -> None:
        disc = self.disc
        for fa in fired:
            if fa.action == "mft" and not disc.mft:
                self._do_mft()
            elif fa.action == "turbine_trip" and not disc.turbine_trip:
                self._do_turbine_trip()
            elif fa.action == "trip_pump" and fa.target is not None:
                self._trip_pump(fa.target, fa.condition_id)
            elif fa.action == "trip_reboiler":
                self._trip_reboiler(fa.condition_id)
            elif fa.action == "shed_nonvital":
                disc.nonvital_connected = False
            elif fa.action == "safety_valve":
                disc.safety_open = fa.value

    def _event_layer(self, aux: Aux) -> None:
        """Discrete-state updates at the step boundary: position clamps, pump
        start completion, plant-dead. (Safety-valve hysteresis and trips come
        through the protection engine.)"""
        p = self.plant
        y = self.y
        valves = (p.fw_valve, p.throttle, p.firing)
        if p.reboiler is not None:
            valves += (p.reboiler.valve,)
        if p.steam_drive is not None:
            valves += (p.steam_drive.valve,)
        for a in valves:
            if y[a.i_x] < 0.0:
                y[a.i_x] = 0.0
            elif y[a.i_x] > 1.0:
                y[a.i_x] = 1.0
        for name in PUMP_NAMES:
            pu = p.pumps[name]
            if y[pu.i_s] < 0.0:
                y[pu.i_s] = 0.0
            if self.disc.pump_modes[name] == MODE_STARTING and y[pu.i_s] >= (
                    0.95 * self.control.fp2.target if self._by_steam(name) else 0.95):
                self.disc.pump_modes[name] = MODE_RUNNING
        all_pumps_stopped = all(
            self.disc.pump_modes[n] in (MODE_STOPPED, MODE_TRIPPED)
            for n in PUMP_NAMES)
        if self.disc.mft and all_pumps_stopped:
            self.disc.plant_dead = True

    def _sample(self, aux: Aux, noisy: bool = True) -> dict[str, float]:
        truth = self.plant.truth(self.t, self.y, aux, self.disc)
        truth["da_lcv_pos"] = self.commands.lcv_x
        truth["makeup_valve_pos"] = self.commands.mu_x
        truth["spill_valve_pos"] = self.commands.spill_x
        if self.solar is not None:
            truth["sunlight"] = self.solar.sunlight
            truth["solar_power"] = self.disc.p_solar
            truth["bus_load"] = aux.p_elec + self.disc.p_solar + self.disc.p_battery
        if self.battery is not None:
            truth["battery_power"] = self.disc.p_battery
            truth["battery_charge"] = self.battery.charge
        rb = aux.reboiler
        if rb is not None:
            truth["outdoor_temp"] = self.outdoor
            truth["reboiler_steam_flow"] = rb.m_steam
            truth["reboiler_tube_pressure"] = rb.p_tube
            truth["reboiler_level"] = rb.level
            truth["heating_pressure"] = self.y[self.plant.reboiler.i_p]
            truth["heating_flow"] = rb.m_heat
            truth["reboiler_valve_pos"] = self.y[self.plant.reboiler.valve.i_x]
            truth["reboiler_drain_pos"] = self.commands.rb_drain_x
        if aux.fp2_drive is not None:
            truth["fp2_speed"] = self.y[self.plant.pumps["fp2"].i_s]
            truth["fp2_steam_flow"] = aux.fp2_drive.m_steam
            truth["fp2_valve_pos"] = self.y[self.plant.steam_drive.valve.i_x]
        self._truth = truth
        return self.sensors.sample(self.t, truth, noisy=noisy)

    def _channels(self) -> dict[str, dict[str, float]]:
        """0.4.1: the non-sensed values protection conditions may read (this
        step's protection transmitters and process values)."""
        return {"protection": self.sensors.last_protection, "process": self._truth}

    def _end_at_envelope(self, reason: str) -> Observation:
        """0.4.1: the plant has left the region the models are valid in. The
        offending state is not accepted (t, y and both hashes stay at the last
        valid step) and the run ends; step() refuses to continue."""
        self.envelope_exit = reason
        obs = replace(self.last_obs, envelope_exit=reason)
        self.last_obs = obs
        return obs

    def _indications(self) -> dict[str, bool | str]:
        d: dict[str, bool | str] = {}
        for n in PUMP_NAMES:
            d[f"{n}_running"] = self.disc.pump_modes[n] == MODE_RUNNING
            d[f"{n}_tripped"] = self.disc.pump_modes[n] == MODE_TRIPPED
        d.update({
            "mft": self.disc.mft,
            "turbine_trip": self.disc.turbine_trip,
            "safety_valve_open": self.disc.safety_open,
            "nonvital_connected": self.disc.nonvital_connected,
            "breaker_closed": self.disc.breaker_closed,
        })
        if self.solar is not None:
            d["solar_connected"] = self.disc.solar_connected
        if self.battery is not None:
            d["battery_connected"] = self.disc.battery_connected
        if self.plant.reboiler is not None:
            d["reboiler_open"] = self.disc.reboiler_open
            d["heat_limited"] = self.control.reboiler.limited_by != ""
        return d

    def _historian_signals(self) -> list[str]:
        extra = ["m_peg", "m_relief", "q_fire", "p_mech", "m_leak", "mft", "turbine_trip",
                 "safety_open", "nonvital_connected", "breaker_closed",
                 "plant_dead", "alarm_count"]
        extra += [f"{n}_mode" for n in PUMP_NAMES]
        return list(self.sensors.spec.keys()) + extra

    def _record(self, aux: Aux, sensed: dict[str, float]) -> None:
        if self.historian is None:
            return
        row = dict(sensed)
        disc = self.disc
        row.update({
            "m_peg": aux.m_peg, "m_relief": aux.m_relief,
            "q_fire": aux.q_fire, "p_mech": aux.p_mech, "m_leak": aux.m_leak,
            "mft": float(disc.mft), "turbine_trip": float(disc.turbine_trip),
            "safety_open": float(disc.safety_open),
            "nonvital_connected": float(disc.nonvital_connected),
            "breaker_closed": float(disc.breaker_closed),
            "plant_dead": float(disc.plant_dead),
            "alarm_count": float(len(self.engine.alarm_states())),
        })
        for n in PUMP_NAMES:
            row[f"{n}_mode"] = _MODE_CODE[disc.pump_modes[n]]
        self.historian.record(self.t, row)

    def step(self, actions: dict | None = None) -> Observation:
        """Advance one step (plan section 3.2 order); returns the observation."""
        assert self.last_obs is not None, "call initialize_steady_state first"
        if self.envelope_exit is not None:
            raise RuntimeError("the run ended at a model-envelope exit "
                               f"({self.envelope_exit}); the state is not valid to continue")
        # 1. scenario events + submitted actions
        self._apply_scenario_events()
        if actions:
            self.apply_actions(actions)
        # 1b. load schedule ramps + load process noise, plant-fault ramps
        #     (all frozen during RK4)
        self.load_driver.advance(self.t)
        if self.solar is not None:
            self.solar.advance((self.start_hour + (self.t + self.dt) / 3600.0) % 24.0,
                               self.solar_limit if self.disc.solar_connected else 0.0,
                               self.disc.solar_factor)
            self.disc.p_solar = self.solar.power
        if self.battery is not None:     # its controller reads the previous observation
            v = self.last_obs.values
            cmd = self.battery_ctl.command(v["mw_out"], v["battery_power"])
            self.battery.set_health(self.disc.battery_power_factor,
                                    self.disc.battery_capacity_factor)
            self.battery.step(cmd if self.disc.battery_connected else 0.0)
            self.disc.p_battery = self.battery.power
        self.fault_driver.advance(self.t)
        if self.plant.reboiler is not None:
            self._weather(self.t + self.dt)
        # 2. controllers on previous sensed observation; the governor on the
        #    previous step's speed pickup
        cmds = self.control.update(self.last_obs.values,
                                   self.sensors.last_protection["frequency"], self.dt,
                                   self.disc.reboiler_open,
                                   self.disc.pump_modes["fp2"] in (MODE_STARTING, MODE_RUNNING))
        if self.disc.mft:
            cmds = replace(cmds, firing_cmd=0.0)
        if self.disc.turbine_trip:
            cmds = replace(cmds, throttle_cmd=0.0)
        if "da_lcv" in self.disc.stuck:   # 0.4.0 M5: the LCV holds; its PI keeps moving
            cmds = replace(cmds, lcv_x=self.disc.stuck["da_lcv"])
        if "makeup_valve" in self.disc.stuck:   # 0.4.0 M5b, same rule
            cmds = replace(cmds, mu_x=self.disc.stuck["makeup_valve"])
        self.commands = cmds
        # 3. integrate. 0.4.1: an exception inside the step (a stage evaluated
        #    outside the property fits) or an accepted state outside the
        #    physical envelope ends the run at the last valid state.
        try:
            y_new, aux = self._rk4()
        except (ArithmeticError, ValueError) as e:
            return self._end_at_envelope(f"integration failed: {type(e).__name__}: {e}")
        why = self.plant.envelope(y_new, aux)
        if why is not None:
            return self._end_at_envelope(why)
        self.y = y_new
        self.tick += 1
        self.t = self.tick * self.dt
        # 4. event layer — protection acts on this step's sensed values (D11)
        sensed = self._sample(aux)
        fired = self.engine.evaluate(self.t, sensed, self._channels())
        self._apply_protective_actions(fired)
        self._event_layer(aux)
        # 5. observation
        obs = Observation(t=self.t, values=sensed,
                          alarms=self.engine.alarm_states(),
                          indications=self._indications(),
                          plant_dead=self.disc.plant_dead)
        # 6. historian + audit + trajectory hash
        self._record(aux, sensed)
        self.audit_acc.accumulate(aux.m_relief, self.dt, aux.m_leak, aux.m_makeup,
                                  aux.m_spill, aux.m_shell_spill,
                                  aux.m_da_vent + (aux.reboiler.m_leak if aux.reboiler else 0.0))
        self._hash.update(self.y.tobytes())
        self._obs_hash.update(observation_bytes(obs))
        self.last_obs = obs
        self.last_aux = aux
        return obs

    def run(self, until: float | None = None) -> Observation:
        """Step until `until` [s] (default: scenario max_t) or plant death."""
        if until is None:
            assert self.scenario is not None
            until = self.scenario.max_t
        obs = self.last_obs
        while self.envelope_exit is None and self.t < until - 0.5 * self.dt:
            obs = self.step()
            if obs.plant_dead or obs.envelope_exit is not None:
                break
        return obs

    def insert_events(self, events: Iterable[ScenarioEvent]) -> None:
        """Add scenario events later than now to a running simulator. At equal times
        the existing ones come first, then these in the order given. They pass the same
        checks as in a scenario file; if one is refused (ValueError), none is added.
        `self.scenario` becomes a new object, so a scenario shared with other
        simulators does not change."""
        sc = self.scenario
        if sc is None:
            raise ValueError("insert_events: this run has no scenario")
        new = [ScenarioEvent(float(e.t), e.type, copy.deepcopy(e.params)) for e in events]
        for e in new:
            if not self.t < e.t < np.inf:
                raise ValueError(f"{sc.name}: {e.type}: time {e.t} s is not after the "
                                 f"present ({self.t:g} s)")
            check_event(sc.name, e.type, e.params)
            self._check_plant_has(sc.name, e)
        if sc.daily_load:
            check_daily_load_events(sc.name, new)
        done, to_come = sc.events[:self._event_idx], sc.events[self._event_idx:]
        self.scenario = replace(sc, events=(
            *done, *sorted((*to_come, *new), key=lambda e: e.t)))

    def reseed_future(self, salt: int) -> None:
        """New random draws from the next step on; the same (seed, salt) at the same
        time gives the same future. The present is kept: plant state, noise values,
        hashes. So copies of one run, each with its own salt, are different futures
        of the same past.

        Copy with `copy.deepcopy`; hashlib objects cannot be deep-copied, so pass
        copies of them in its memo, and copy a `ProcedureRunner` in the same call
        (tests/test_reseed.py, `snap`). `ActionRecorder` refuses a reseeded run."""
        self.streams.reseed(salt)
        self.sensors.drop_drawn_ahead()

    def loop_state(self) -> dict:
        """Read-only controller state for consumers that act like an operator
        (0.4.0 M6: the background-operator runner; the panel's frame.loops
        carries the same information). Never truth: these are the controllers'
        own settings and outputs."""
        c = self.control
        out: dict = {"load_ref_mw": c.load_ref / 1e6}
        for name in ("drum_level", "drum_pressure", "da_level"):
            pi = c.loop(name)
            out[f"{name}.mode"] = pi.mode
            out[f"{name}.setpoint"] = pi.sp
            out[f"{name}.output"] = pi.output
        if self.battery_ctl is not None:
            out["battery.mode"] = self.battery_ctl.mode
            out["battery.gen_target_mw"] = self.battery_ctl.target / 1e6
        if c.reboiler is not None:
            for name in ("reboiler_pressure", "reboiler_level"):
                pi = c.loop(name)
                out[f"{name}.mode"] = pi.mode
                out[f"{name}.setpoint"] = pi.sp
                out[f"{name}.output"] = pi.output
            out["reboiler.heat_limit_mw"] = c.reboiler.heat_limit / 1e6
            out["reboiler.limited_by"] = c.reboiler.limited_by
        if c.fp2 is not None:
            out["fp2_speed.mode"] = c.fp2.pi.mode
            out["fp2_speed.setpoint"] = c.fp2.pi.sp
            out["fp2_speed.output"] = c.fp2.pi.output
            out["fp2.speed"] = c.fp2.target
        return out

    @property
    def state_history_hash(self) -> str:
        """SHA-256 over every post-step state vector so far (T5)."""
        return self._hash.hexdigest()

    @property
    def observation_hash(self) -> str:
        """SHA-256 over every observation `step()` has returned so far
        (encoding: `hotwell.sensors.observation_bytes`). The state hash covers
        the plant; this one covers what a consumer actually saw — they diverge
        in meaning once sensor noise exists (0.4.0)."""
        return self._obs_hash.hexdigest()

    # ------------------------------------------------------------ steady state

    def initialize_steady_state(self, load_mw: float) -> Observation:
        """Construct + polish a steady state at the commanded load [MW electric].

        Analytic back-calculation gives the initial guess; scipy.optimize.root
        on the derivative function (with loop-equilibrium conditions replacing
        the degenerate actuator rows) polishes it. Controllers are initialized
        bumpless at the solved outputs.
        """
        plant = self.plant
        cfg = self.cfg
        p0 = cfg["design"]["p_drum"]
        p_rated = cfg["design"]["p_rated"]
        # load_mw is the load on the bus. A solar field carries part of it and the
        # generator the rest: load_w, equal to load_mw without a field or sun.
        p_solar = 0.0
        if self.solar is not None:
            self.solar.reset(self.start_hour)
            p_solar = self.disc.p_solar = self.solar.power
        load_w = load_mw * 1e6 - p_solar
        if self.battery is not None:      # starts idle, holding the generator where it is
            self.battery.reset()
            self.battery_ctl.reset(load_w)
            self.disc.p_battery = 0.0
        vf_frac = cfg["loads"]["vital_fraction"]

        # load_mw is the commanded GROSS electrical output. Station service
        # (running pump motors, 0.3.0) is part of it, so the abstract blocks
        # absorb the remainder — that keeps the droop equilibrium exactly at
        # f0 with load_ref = load_w, and mw_out reading load_mw at t = 0.
        # The pump draw depends on the solved flows, so the block power is an
        # unknown of the root solve below.
        def set_blocks(p_station_service: float) -> None:
            p_blocks = load_w + p_solar - p_station_service
            plant.loads.vital.p0 = vf_frac * p_blocks
            plant.loads.nonvital.p0 = (1.0 - vf_frac) * p_blocks

        set_blocks(0.0)
        self.control.load_ref = load_w

        tp = plant.turbine.tp
        rp = plant.turbine.rp
        omega0 = rp.omega0

        # --- analytic construction (design-point flows scaled to this load)
        from hotwell import steam_properties as sp
        x_thr = tp.x_rated * load_w / p_rated
        m_turb = tp.k_t * x_thr * p0
        p_chest = x_thr * p0

        da = plant.deaerator
        p_cond = plant.condenser.p_cond(m_turb, 0.0)
        h_c = sp.hf_t(sp.tsat_lowp(p_cond))
        rb = plant.reboiler
        rb_x = rb_xd = 0.0
        held: dict[int, float] = {}       # states known beforehand, held in the solve
        if rb is None:
            m_peg = da.m_pegging(m_turb, h_c, p0, sp.h_g(p0))
            m_fw = m_turb + m_peg
        else:
            # At drum pressure p0 the reboiler's equilibrium does not depend on the
            # rest of the plant, so it is computed directly and held in the solve.
            self.control.reboiler.reset()
            self._weather(0.0)
            q_heat = self.disc.q_heat_demand
            y_rb = plant.registry.initial_vector()
            rb_x, rb_xd = rb.steady_init(y_rb, p0, sp.h_g(p0), da.p.p_da, q_heat)
            held = {i: float(y_rb[i]) for i in (rb.valve.i_x, rb.i_p, rb.i_m)}
            f = rb.flows(y_rb.tolist(), p0, sp.h_g(p0), da.p.p_da, q_heat, rb_xd)
            m_peg, _ = da.pegging_and_vent(m_turb, h_c, f.m_drain, f.h_drain, p0, sp.h_g(p0))
            m_fw = m_turb + m_peg + f.m_steam
        q_fire = m_fw * (sp.h_g(p0) - da.h_fw)
        x_fir = q_fire / (plant.eta_comb * plant.q_fuel_max)

        y = self.plant.registry.initial_vector()
        reg = plant.registry
        y[reg.index("fw_valve.x")] = 0.6
        y[reg.index("throttle.x")] = x_thr
        y[reg.index("firing.x")] = x_fir
        y[reg.index("cp1.s")] = 1.0
        y[reg.index("cp2.s")] = 0.0
        y[reg.index("fp1.s")] = 1.0
        y[reg.index("fp2.s")] = 0.0
        if plant.steam_drive is not None:      # FP-2 starts at rest, as its motor would
            self.control.fp2.reset()
            held |= {plant.pumps["fp2"].i_s: 0.0, plant.steam_drive.valve.i_x: 0.0}
        for i, v in held.items():
            y[i] = v
        plant.drum.steady_init(y, p0, m_fw, q_fire)
        if plant.economizer is not None:
            plant.economizer.steady_init(y, m_fw, q_fire, da.h_fw)
        y[reg.index("chest.p")] = p_chest
        y[reg.index("rotor.omega")] = omega0
        y[reg.index("hotwell.M")] = plant.condenser.m_init(992.6)
        y[reg.index("da.M")] = da.m_nominal()

        # --- scipy root polish: unknowns = states + lcv_x + block power
        i_fw = reg.index("fw_valve.x")
        i_thr = reg.index("throttle.x")
        i_fir = reg.index("firing.x")
        i_omega = reg.index("rotor.omega")
        pump_idx = [i for i in (plant.pumps[n].i_s for n in PUMP_NAMES) if i not in held]
        n_p = len(pump_idx)
        # NOTE: hotwell.M's mass-balance row is linearly dependent with da.M's
        # at the solution (both pin the same condensate flow), so the hotwell
        # is pinned by LEVEL = nominal instead; dM_hw/dt = 0 then follows.
        # The drum model contributes its own derivative rows and scales.
        slow_idx = plant.drum.state_indices() + [
            reg.index(k) for k in ("chest.p", "rotor.omega", "da.M")]
        slow_scale = np.array(plant.drum.deriv_scales() + [1e4, 1e-2, 1.0])
        # D2: optional components append their own rows after the existing ones
        # (when absent nothing executes: identical index list and scale array).
        eco = plant.economizer
        if eco is not None:
            slow_idx += eco.state_indices()
            slow_scale = np.concatenate([slow_scale, eco.deriv_scales()])
        n_slow = len(slow_idx)
        # every unknown needs exactly one residual row (pump rows + slow rows + 5
        # loop/level rows + 1 block-power row + held states = n states + lcv_x + P_b); a
        # missing row would leave an unwritten np.empty slot below
        assert n_p + n_slow + 6 + len(held) == reg.n + 2, (
            f"steady-state residual has {n_p + n_slow + 6 + len(held)} rows "
            f"for {reg.n + 2} unknowns")
        disc = self.disc

        # nondimensionalize the unknowns (state spans, 1.0 for lcv, 1 MW for
        # the block power) so hybr's finite-difference steps are sensible
        # across 8 orders of magnitude
        u_char = np.concatenate([reg.spans(), [1.0, 1.0e6]])

        # ONE joint solve. The power of the abstract load blocks, P_b, is an
        # unknown with its own row P_b = load - station service, so the blocks
        # are consistent with the solved flows by construction. (Until 0.5 the
        # blocks were set by a fixed-point loop around up to six warm-started
        # solves; a later pass could step into a flat region of the residual
        # and stall, and whether it did depended on round-off, so the loads at
        # which initialisation failed moved with any change to the plant.)
        def residual(u_scaled: np.ndarray) -> np.ndarray:
            u = u_scaled * u_char
            yy = u[:reg.n]
            lcv = u[reg.n]
            p_b = u[reg.n + 1]
            set_blocks(load_w + p_solar - p_b)   # set_blocks takes the station service
            cmds = Commands(fw_cmd=yy[i_fw], throttle_cmd=yy[i_thr],
                            firing_cmd=yy[i_fir], lcv_x=lcv, rb_cmd=rb_x, rb_drain_x=rb_xd)
            ydot, aux = plant.deriv(yy, cmds, disc)
            r = np.empty(reg.n + 2)
            r[0:n_p] = ydot[pump_idx]
            r[n_p:n_p + n_slow] = ydot[slow_idx] / slow_scale
            k = n_p + n_slow
            r[k] = (aux.hw_level_rel - plant.condenser.p.hw_level_init) / 1e-3
            r[k + 1] = (aux.p_drum - p0) / 1e4
            r[k + 2] = plant.drum_level_measured(aux) / 1e-3
            r[k + 3] = aux.da_level_rel / 1e-3
            r[k + 4] = (yy[i_omega] - omega0) / 1e-3
            r[k + 5] = (p_b - (load_w + p_solar - aux.p_station_service)) / 1e3
            for j, (i, v) in enumerate(held.items()):
                r[k + 6 + j] = (yy[i] - v) / u_char[i]
            return r

        # n+2 unknowns (states + lcv_x + P_b) / n+2 residuals: the three
        # actuator derivative rows are degenerate (cmd := position) and are
        # replaced by the loop-equilibrium conditions in the last rows.
        # Starting block power: load minus the station service at the
        # analytic guess.
        #
        # Valve positions of the starting point: the feed valve and the
        # deaerator level valve are each solved (bracketed, the flow is
        # monotone in the position) for the flow the analytic construction
        # wants. A fixed 0.6 at every load put the start far enough from the
        # root at low load that hybr's first step could reach a negative
        # position, where the valve flow is clamped and the residual is flat.
        def _valve_for(flow_of_x, target: float, what: str) -> float:
            if flow_of_x(1.0) < target:
                raise RuntimeError(
                    f"steady-state init: {what} wide open passes "
                    f"{flow_of_x(1.0):.2f} kg/s, less than the {target:.2f} kg/s "
                    f"needed at {load_mw:g} MW")
            return float(brentq(lambda x: flow_of_x(x) - target, 1e-3, 1.0,
                                xtol=1e-12))

        def _fw_flow(x: float) -> float:
            y[i_fw] = x
            return plant.deriv(y, Commands(fw_cmd=x, throttle_cmd=y[i_thr],
                                           firing_cmd=y[i_fir], lcv_x=0.6,
                                           rb_drain_x=rb_xd), disc)[1].m_fw

        y[i_fw] = _valve_for(_fw_flow, m_fw, "feed valve")

        def _cond_flow(x: float) -> float:
            return plant.deriv(y, Commands(fw_cmd=y[i_fw], throttle_cmd=y[i_thr],
                                           firing_cmd=y[i_fir], lcv_x=x,
                                           rb_drain_x=rb_xd), disc)[1].m_cond

        lcv0 = _valve_for(_cond_flow, m_turb, "deaerator level valve")
        _, aux0 = plant.deriv(y, Commands(fw_cmd=y[i_fw], throttle_cmd=y[i_thr],
                                          firing_cmd=y[i_fir], lcv_x=lcv0,
                                          rb_drain_x=rb_xd), disc)
        u0 = np.concatenate([y, [lcv0, load_w + p_solar - aux0.p_station_service]])
        sol = root(residual, u0 / u_char, method="hybr", options={"xtol": 1e-13})
        # hybr's own success flag is not the criterion (it reports "not making
        # good progress" at an already-converged point); judge the solve by
        # the residual it reached. The authoritative equilibrium check on the
        # final state is below.
        if not sol.success and float(np.max(np.abs(sol.fun))) > 1e-6:
            raise RuntimeError(f"steady-state root failed: {sol.message}")
        u_sol = sol.x * u_char
        set_blocks(load_w + p_solar - float(u_sol[reg.n + 1]))
        sc = self.scenario
        if sc is not None and sc.daily_load:
            mw0 = sc.load_at(self.start_hour)
            if abs(mw0 - load_mw) > 1e-9:
                raise ValueError(f"{sc.name}: initial load {load_mw} MW differs from the "
                                 f"daily_load at the start ({mw0:g} MW)")
            nv0 = plant.loads.nonvital.p0
            self.load_driver.daily = lambda t: nv0 + (
                sc.load_at(self.start_hour + t / 3600.0) - mw0) * 1e6
        self.y = u_sol[:reg.n].copy()
        lcv_x = float(u_sol[reg.n])

        # --- controllers bumpless at solved outputs
        self.tick = 0   # steps taken; time is tick * dt, never an accumulated sum
        self.t = 0.0
        cmds = Commands(fw_cmd=float(self.y[i_fw]),
                        throttle_cmd=float(self.y[i_thr]),
                        firing_cmd=float(self.y[i_fir]), lcv_x=lcv_x,
                        rb_cmd=rb_x, rb_drain_x=rb_xd)
        self.commands = cmds
        # Authoritative equilibrium gate (the T2 measure), independent of
        # hybr's progress bookkeeping above.
        resid_norm = self.steady_state_residual_norm()
        if resid_norm > 1e-7:
            raise RuntimeError(
                f"steady-state init not at equilibrium: scaled |ydot|_max = "
                f"{resid_norm:.3e} (limit 1e-7)")
        _, aux = plant.deriv(self.y, cmds, disc)
        self.control.drum_level.initialize(cmds.fw_cmd, plant.drum_level_measured(aux))
        if self.control.three_element:
            # trim output at equilibrium = feed - measured steam = pegging flow
            m_rb = aux.reboiler.m_steam if aux.reboiler is not None else 0.0
            self.control.fw_trim.initialize(aux.m_fw - aux.m_throttle - m_rb,
                                            plant.drum_level_measured(aux))
            self.control.fw_flow.sp = aux.m_fw
            self.control.fw_flow.initialize(cmds.fw_cmd, aux.m_fw)
        self.control.drum_pressure.initialize(cmds.firing_cmd, aux.p_drum)
        self.control.da_level.initialize(lcv_x, aux.da_level_rel)
        if rb is not None:
            self.control.reboiler.pressure.initialize(rb_x, float(self.y[rb.i_p]))
            self.control.reboiler.level.initialize(rb_xd, rb.level(self.y.tolist()))
        # Makeup closed with I = 0, NOT initialize(0, pv): that would set
        # I = -kp*(sp - pv) and move the opening point from the setpoint up to the
        # current level (M5b gate G1 diagnosis).
        hw = self.control.hotwell_level
        hw.integ, hw.output, hw.manual_cmd = 0.0, 0.0, 0.0
        # Spill closed with I = 0, for the same reason (opening point = setpoint).
        hs = self.control.hotwell_spill
        hs.integ, hs.output, hs.manual_cmd = 0.0, 0.0, 0.0

        # Noise-free and draw-free: the controllers were just initialised
        # bumpless at these values, and the I2 draw count is per step().
        sensed = self._sample(aux, noisy=False)
        obs = Observation(t=self.t, values=sensed, alarms=[],
                          indications=self._indications(), plant_dead=False)
        self.last_obs = obs
        self.last_aux = aux
        self.audit_acc.reset(self.t, plant.total_water_mass(self.y, aux))
        self.historian = Historian(self._historian_signals(), self.dt)
        self._record(aux, sensed)
        return obs

    def read_local(self, name: str) -> LocalReading:
        """Read a local indicator (`hotwell.local`, e.g. "drum_glass") now: the true
        value at the last step, with reading error and resolution. Changes nothing
        but the indicator's own random stream."""
        if self.last_aux is None:
            raise RuntimeError("read_local before initialisation")
        return self.local.read(name, self.last_aux, self.t)

    def steady_state_residual_norm(self) -> float:
        """Max |scaled derivative| at the current state (T2 check)."""
        ydot, _ = self.plant.deriv(self.y, self.commands, self.disc)
        spans = self.plant.registry.spans()
        return float(np.max(np.abs(ydot) / spans))

    def audit(self) -> AuditReport:
        """Mass/energy closure report at the current state."""
        aux = self.last_aux
        assert aux is not None
        return self.audit_acc.report(
            self.t, self.plant.total_water_mass(self.y, aux),
            aux.q_fire, aux.p_elec, aux.q_cond_duty, aux.p_damping,
            e_in=aux.m_makeup * aux.h_makeup,
            e_out=aux.m_leak * aux.h_leak
            + (aux.m_spill + aux.m_shell_spill) * aux.h_spill
            + ((aux.reboiler.q + aux.reboiler.m_leak * aux.reboiler.h_drain)
               if aux.reboiler is not None else 0.0)
            + aux.m_da_vent * aux.h_da_vent
            + (aux.fp2_drive.power if aux.fp2_drive is not None else 0.0))

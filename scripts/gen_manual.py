#!/usr/bin/env python3
"""Regenerate the generated blocks of docs/manual/*.md from the contracts.

Usage:
    python scripts/gen_manual.py           rewrite every generated block in place
    python scripts/gen_manual.py --check   exit 1 (and list the files) if any
                                           block is stale; changes nothing

A block is the text between
    <!-- BEGIN GENERATED: <name> -->   and   <!-- END GENERATED: <name> -->
Everything outside the markers is hand-written prose and is never touched.
Sources: OBSERVATION_SPEC, ACTION_SCHEMA, the protection table, the procedure
YAML, the baseline config, and a live steady-state init at 60 MW (two_state +
1E, the baseline). tests/test_manual_sync.py runs the same renderer in memory
and fails on any difference.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

from hotwell import steam_properties as sp
from hotwell import units as U
from hotwell.actions import ACTION_SCHEMA, OPTIONAL_ACTIONS
from hotwell.local import LOCAL_SPEC
from hotwell.plant import load_config
from hotwell.procedures import load_procedures
from hotwell.protection.tables import load_protection_table
from hotwell.sensors import OBSERVATION_SPEC, OPTIONAL_INSTRUMENTS
from hotwell.simulator import Simulator

ROOT = Path(__file__).resolve().parents[1]
MANUAL = ROOT / "docs" / "manual"
BLOCK = re.compile(r"(<!-- BEGIN GENERATED: (\w+) -->\n)(.*?)(<!-- END GENERATED: \2 -->)",
                   re.S)


def _table(header: list[str], rows: list[list[str]]) -> str:
    out = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    out += ["| " + " | ".join(str(c) for c in r) + " |" for r in rows]
    return "\n".join(out) + "\n"


def _g(x: float, sig: int = 4) -> str:
    return f"{x:.{sig}g}"


def _si(x: float, unit: str) -> str:
    """Readable SI: Pa -> kPa / MPa, W -> MW; otherwise the unit as given."""
    if unit == "Pa":
        return f"{_g(x / 1e6)} MPa" if abs(x) >= 1e6 else f"{_g(x / 1e3)} kPa"
    if unit == "W":
        return f"{_g(x / 1e6)} MW"
    return f"{_g(x)} {unit}".rstrip() if unit != "-" else _g(x)


# ------------------------------------------------------------------ blocks

def block_design_point() -> str:
    sim = Simulator(load_config(), seed=0)
    sim.initialize_steady_state(60.0)
    a, tb = sim.last_aux, sim.plant.turbine
    reg, y = sim.plant.registry, sim.y   # design point = TRUTH, not sensed values
    cfg = sim.cfg
    t_drum = sp.tsat(a.p_drum)
    rows = [
        ["Electrical output (gross, incl. station service)", f"{a.p_elec / 1e6:.3f} MW", ""],
        ["Station service (running pump motors)", f"{a.p_station_service / 1e3:.1f} kW", ""],
        ["Bus frequency", "60.00 Hz", ""],
        ["Drum pressure", f"{a.p_drum / 1e6:.3f} MPa", U.fmt("drum_pressure", a.p_drum)],
        ["Drum saturation temperature", f"{t_drum - 273.15:.1f} °C",
         U.DEGF_FROM_K.fmt(t_drum)],
        ["Main steam (turbine) flow", f"{a.m_throttle:.2f} kg/s",
         U.fmt("steam_flow", a.m_throttle)],
        ["Pegging steam to the deaerator", f"{a.m_peg:.2f} kg/s", U.KLB_HR.fmt(a.m_peg)],
        ["Feedwater flow", f"{a.m_fw:.2f} kg/s", U.fmt("feed_flow", a.m_fw)],
        ["Condensate flow", f"{a.m_cond:.2f} kg/s", U.fmt("condensate_flow", a.m_cond)],
        ["Makeup flow (normally zero)", f"{a.m_makeup:.2f} kg/s", U.fmt("makeup_flow", a.m_makeup)],
        ["Spill flow (normally zero)", f"{a.m_spill:.2f} kg/s", U.fmt("spill_flow", a.m_spill)],
        ["Effective firing heat to fluid", f"{a.q_fire / 1e6:.1f} MW", ""],
        ["Condenser pressure", f"{a.p_cond / 1e3:.2f} kPa abs", U.fmt("cond_pressure", a.p_cond)],
        ["Condenser duty", f"{a.q_cond_duty / 1e6:.1f} MW", ""],
        ["Deaerator pressure (fixed)", f"{cfg['deaerator']['p_da'] / 1e3:.0f} kPa abs",
         U.fmt("da_pressure", cfg["deaerator"]["p_da"])],
        ["Turbine specific work / derived efficiency",
         f"{tb.specific_work(a.p_drum, a.p_cond) / 1e3:.1f} kJ/kg / {tb.eta_t:.4f}", ""],
        ["Throttle / feed reg valve / firing / DA LCV position",
         f"{y[reg.index('throttle.x')]:.4f} / {y[reg.index('fw_valve.x')]:.4f} / "
         f"{y[reg.index('firing.x')]:.4f} / {sim.commands.lcv_x:.4f}", ""],
        ["FP-1 NPSH margin", f"{a.feed_flow.margin[0]:.2f} m",
         U.fmt("fp1_npsh_margin", a.feed_flow.margin[0])],
        ["CP-1 NPSH margin", f"{a.cond_flow.margin[0]:.2f} m",
         U.fmt("cp1_npsh_margin", a.cond_flow.margin[0])],
        ["Total water inventory", f"{sim.audit().mass_total / 1e3:.2f} t", ""],
    ]
    return _table(["Quantity (rated, 60 MW)", "SI", "Customary"], rows)


def block_equipment() -> str:
    cfg = load_config()
    pc = cfg["pumps"]
    rows = []
    for cls, names in (("condensate", "CP-1, CP-2"), ("feed", "FP-1, FP-2")):
        p = pc[cls]
        h_svc = p["h0"] - p["k"] * p["q_rated"] ** 2
        rows.append([f"{cls.capitalize()} pumps ({names}), 2 x 100 %",
                     f"{p['q_rated']:.4f} m³/s service; shutoff head {p['h0']:.0f} m; "
                     f"{h_svc:.0f} m at service flow; motor {p['p_motor_rated'] / 1e3:.0f} kW; "
                     f"rated current {p['i_rated']:.0f} A"])
    t = cfg["turbine"]
    rows.append(["Turbine", f"throttle k_t {t['k_t']:.4e} kg/(s·Pa), rated position "
                 f"{t['x_rated']}, specific work {t['w_design'] / 1e3:.0f} kJ/kg at design, "
                 f"steam chest lag {t['tau_chest']} s"])
    r = cfg["rotor"]
    rows.append(["Generator / rotor", f"{r['s_rating'] / 1e6:.0f} MVA, H = {r['h_inertia']} s, "
                 f"{r['f0']:.0f} Hz, 2-pole (3600 rpm)"])
    c = cfg["condenser"]
    rows.append(["Condenser / hotwell", f"{c['p0'] / 1e3:.1f} kPa at zero exhaust + "
                 f"{c['p_load_slope'] / 1e3:.1f} kPa at rated exhaust; hotwell area "
                 f"{c['a_hotwell']} m², nominal level {c['hw_level_nominal']} m above bottom, "
                 f"{c['z_hw']} m above CP suction; lowest tube row {c['tube_bottom']} m "
                 f"above bottom, tube bundle {c['bundle_height']} m tall, shell top "
                 f"{c['shell_height']} m above bottom"])
    d = cfg["deaerator"]
    rows.append(["Deaerator", f"fixed {d['p_da'] / 1e3:.0f} kPa abs; area {d['area']} m², "
                 f"nominal level {d['level_nominal']} m, {d['z_da']} m above FP suction; "
                 f"tank {d['height']} m tall, overflow to the hotwell from "
                 f"{d['overflow_level']} m"])
    ts = cfg["drum"]["two_state"]
    rows.append(["Drum (two-state model)", f"{ts['v_total']} m³ total, {ts['v_liq_nwl']} m³ "
                 f"liquid at NWL, waterplane {ts['a_waterplane']} m²"])
    f = cfg["firing"]
    rows.append(["Firing", f"{f['q_fuel_max'] / 1e6:.0f} MW fuel at 100 %, combustion "
                 f"efficiency {f['eta_comb']}"])
    mu = cfg["makeup"]
    rows.append(["Makeup (CST → condenser)", f"tank at atmospheric pressure, "
                 f"{mu['t_cst'] - 273.15:.0f} °C, {mu['z_cst']} m above the condenser inlet; "
                 f"makeup valve passes {mu['capacity_design']:.0f} kg/s wide open at design "
                 f"vacuum (drawn in by the condenser vacuum)"])
    rows.append(["Spill (condensate pump discharge → CST)", f"spill valve passes "
                 f"{cfg['spill']['capacity_design']:.0f} kg/s wide open at the 60 MW design "
                 f"point; driven by condensate pump discharge pressure against the tank "
                 f"head, so no flow without a condensate pump running"])
    sv = cfg["safety_valve"]
    rows.append(["Drum safety valve", f"lifts {sv['p_open'] / 1e6:.2f} MPa "
                 f"({U.PSIG.fmt(sv['p_open'])}), reseats {sv['p_reseat'] / 1e6:.2f} MPa "
                 f"({U.PSIG.fmt(sv['p_reseat'])})"])
    for name, a in cfg["actuators"].items():
        rows.append([f"Actuator: {name}", f"lag {a['tau']} s, max slew {a['rate']} /s"])
    return _table(["Equipment", "Data (baseline config)"], rows)


#: optional equipment (config sections) and everything it brings: chapters 09 to 11
OPTIONS = ("solar", "battery")
REBOILER = ("reboiler",)
STEAM_PUMP = ("steam_pump",)
ALL_SPECS = OBSERVATION_SPEC + tuple(
    s for o in OPTIONS + REBOILER + STEAM_PUMP for s in OPTIONAL_INSTRUMENTS[o])
ALL_UNITS = {**U.INSTRUMENT_UNITS, **U.OPTIONAL_INSTRUMENT_UNITS}


def block_opt_equipment() -> str:
    cfg = load_config()
    s, b = cfg["solar"], cfg["battery"]
    return _table(["Equipment", "Data (baseline config)"], [
        ["Solar field", f"{s['p_rated'] / 1e6:.0f} MW at {s['g_rated']:.0f} W/m² on level "
         f"ground; latitude {s['latitude_deg']:g}°, day {s['day_of_year']} of the year; "
         f"a cloud takes about {s['tau_field']:.0f} s to cross it; output changes at most "
         f"{s['rate'] * s['p_rated'] / 1e6:.1f} MW per second"],
        ["Battery", f"{b['p_max'] / 1e6:.0f} MW charging or discharging; "
         f"{b['energy_mwh']:.0f} MWh, used between {b['charge_min']:.0%} and "
         f"{b['charge_max']:.0%} charge; {1 - b['efficiency']:.0%} lost each way; power "
         f"fades out over the last {b['fade']:.0%} before a limit"],
        ["Battery controller", f"generator target and manual power move at "
         f"{b['ramp'] * 60 / 1e6:.0f} MW per minute"]])


def block_rb_equipment() -> str:
    r = load_config()["reboiler"]
    lim = load_config()["control"]["reboiler_limiter"]
    c = 273.15
    return _table(["Equipment", "Data (baseline config)"], [
        ["Reboiler", f"{r['q_design'] / 1e6:.0f} MW to the customer at full demand; heating "
         f"steam at {r['p_heat'] / 1e6:g} MPa; customer's water returns at "
         f"{r['t_feed'] - c:.0f} °C"],
        ["Heat demand", f"none at {r['t_balance'] - c:.0f} °C outdoors, full at "
         f"{r['t_coldest'] - c:.0f} °C, linear between"],
        ["Supply valve", f"{r['x_design']:.0%} open at full demand; lag {r['valve_tau']:g} s, "
         f"max slew {r['valve_rate']:g} /s; tube pressure held at or below "
         f"{r['p_tube_max'] / 1e6:g} MPa"],
        ["Drain tank", f"normal level {r['level_nominal']:g} m; tubes flood from "
         f"{r['level_flood']:g} m and are covered at {r['level_top']:g} m"],
        ["Low drum pressure limiter", f"starts to shut the supply valve at "
         f"{lim['p_start'] / 1e6:g} MPa, shut at {lim['p_shut'] / 1e6:g} MPa"]])


def block_sp_equipment() -> str:
    cfg = load_config()
    p, c = cfg["steam_pump"], cfg["control"]
    return _table(["Equipment", "Data (baseline config)"], [
        ["Pump", f"as FP-1; {p['eta_pump']:.0%} efficient at rated flow"],
        ["Drive", f"single-stage turbine, {p['eta_drive']:.0%} of the ideal work at rated "
         f"speed; {p['t_acc']:g} s from standstill to rated speed at rated torque, unloaded"],
        ["Steam control valve", f"{p['x_design']:.0%} open at rated load; lag "
         f"{p['valve_tau']:g} s, max slew {p['valve_rate']:g} /s"],
        ["Speed controller", f"setpoint moves {c['fp2_speed_ramp']:.0%} of rated speed per "
         f"second; {c['fp2_speed_target']:.0%} speed unless the operator changes it"]])


def _opt_specs(options) -> list:
    return [s for o in options for s in OPTIONAL_INSTRUMENTS[o]]


def _opt_acts(options) -> list:
    return [a for o in options for a in OPTIONAL_ACTIONS[o]]


def block_instruments(specs=OBSERVATION_SPEC) -> str:
    rows = []
    for s in specs:
        cu = ALL_UNITS[s.name]
        lo, hi = cu.convert(s.lo), cu.convert(s.hi)
        rows.append([f"`{s.name}`", s.description, s.units,
                     f"{_si(s.lo, s.units)} … {_si(s.hi, s.units)}",
                     _si(s.resolution, s.units), f"{min(lo, hi):.{cu.decimals}f} … "
                     f"{max(lo, hi):.{cu.decimals}f} {cu.unit}"])
    return _table(["Instrument", "Measures", "SI unit", "SI range", "Resolution",
                   "Customary range"], rows)


def block_local() -> str:
    lc = load_config().get("local_indicators", {})
    rows = []
    for s in LOCAL_SPEC:
        c = lc.get(s.name, {})
        rows.append([f"`{s.name}`", s.description, f"`{s.truth}`",
                     f"{_si(s.lo, 'm')} … {_si(s.hi, 'm')}",
                     f"{c.get('resolution', 0.0127) / 0.0254:g} in",
                     f"{c.get('sigma', 0.00635) / 0.0254:g} in"])
    return _table(["Indicator", "Reads", "True value (`Aux`)", "Visible range",
                   "Resolution", "Reading error (1 sigma)"], rows)


def block_actions(schema=ACTION_SCHEMA) -> str:
    rows = []
    for a in schema:
        b = "" if a.lo is None else f"{_g(a.lo)} … {_g(a.hi)}"
        rows.append([f"`{a.key}`", a.kind, b, a.description, a.validity])
    return _table(["Action", "Type", "Bounds", "Effect", "Accepted when"], rows)


def block_loops() -> str:
    c = load_config()["control"]
    rows = [
        ["Governor", "its own speed pickup", "throttle", "load reference (operator)",
         f"pure droop R = {c['governor']['droop']}", "always auto"],
        ["Drum level, single-element", "sensed drum level", "feed reg valve", "0 m (NWL)",
         f"kp {c['drum_level']['kp']}, ki {c['drum_level']['ki']}",
         "`loop.drum_level.mode`"],
        ["Drum level, three-element (option)", "drum level → flow trim; feed flow → valve",
         "feed reg valve", "0 m; demand = steam flow + trim",
         f"trim kp {c['drum_level_3e']['trim']['kp']}, ki {c['drum_level_3e']['trim']['ki']}; "
         f"flow kp {c['drum_level_3e']['flow']['kp']}, ki {c['drum_level_3e']['flow']['ki']}",
         "`loop.drum_level.mode`"],
        ["Drum pressure (boiler master)", "sensed drum pressure", "firing rate",
         f"{load_config()['design']['p_drum'] / 1e6:.1f} MPa",
         f"kp {c['drum_pressure']['kp']:.2e}, ki {c['drum_pressure']['ki']:.1e}",
         "`loop.drum_pressure.mode`"],
        ["Deaerator level", "sensed DA level", "DA LCV (direct)", "0 m (nominal)",
         f"kp {c['da_level']['kp']}, ki {c['da_level']['ki']}", "`loop.da_level.mode`"],
        ["Hotwell level (makeup)", "sensed hotwell level", "makeup valve (direct)",
         f"{c['hotwell_level']['setpoint']} m (below normal; closed in normal operation)",
         f"kp {c['hotwell_level']['kp']}, ki {c['hotwell_level']['ki']}, "
         f"{c['hotwell_level'].get('anti_windup', 'backcalc')} anti-windup",
         "`loop.hotwell_level.mode`"],
        ["Hotwell level (spill)", "sensed hotwell level", "spill valve (direct)",
         f"{c['hotwell_spill']['setpoint']} m (above normal; closed in normal operation)",
         f"kp {c['hotwell_spill']['kp']}, ki {c['hotwell_spill']['ki']} (reverse-acting: "
         f"opens as the level rises), "
         f"{c['hotwell_spill'].get('anti_windup', 'backcalc')} anti-windup",
         "`loop.hotwell_spill.mode`"],
    ]
    return _table(["Loop", "Measures", "Moves", "Setpoint", "Tuning", "Auto/manual"], rows)


_ACTION_WORDS = {"alarm": "alarm only", "mft": "master fuel trip",
                 "turbine_trip": "turbine trip", "shed_nonvital": "shed non-vital load",
                 "safety_valve": "safety valve lifts",
                 "trip_reboiler": "trip the reboiler"}


def _actions_text(c) -> str:
    """Protection actions in operator words (not the engine's identifiers)."""
    words = []
    for a in c.actions:
        if a == "trip_pump":
            words.append(f"trip {c.target.upper()[:2]}-{c.target[2:]}")
        else:
            words.append(_ACTION_WORDS[a])
    return ", ".join(words)


def _cond_text(c) -> str:
    sig = c.signal
    op = {"lt": "<", "gt": ">"}[c.op]
    unit = next(s.units for s in ALL_SPECS if s.name == sig)
    si = _si(c.setpoint, unit)
    cu = ALL_UNITS[sig]
    cust = cu.fmt(c.setpoint)
    if cu.unit == unit:
        return f"`{sig}` {op} {si}"
    if cu.scale < 0:   # vacuum: the inequality flips in customary units
        op_c = {"<": ">", ">": "<"}[op]
        return f"`{sig}` {op} {si} ({op_c} {cust})"
    return f"`{sig}` {op} {si} ({op} {cust})"


#: 0.4.1: what each protection channel (tables.CHANNELS) reads, in manual words
_CHANNEL_WORDS = {"sensed": "the instrument", "protection": "trip transmitter",
                  "process": "process (self-acting)"}


def _optional_conditions(options=OPTIONS) -> list:
    base = {c.id for c in load_protection_table().conditions}
    return [c for c in load_protection_table(options=options).conditions if c.id not in base]


def block_protection(conditions=None) -> str:
    rows = []
    for c in load_protection_table().conditions if conditions is None else conditions:
        acts = _actions_text(c)
        extra = f"; reseats {c.reseat / 1e6:.2f} MPa" if c.reseat else ""
        rows.append([f"`{c.id}`", " / ".join(c.label), _cond_text(c),
                     _CHANNEL_WORDS[c.channel], f"{_g(c.delay)} s",
                     "yes" if c.latching else "no", acts + extra])
    return _table(["Id", "Window legend", "Condition", "Reads", "Delay", "Latching",
                   "Action"], rows)


def _cond_md(c: dict) -> str:
    if "signal" in c:
        op = {"lt": "<", "gt": ">", "le": "≤", "ge": "≥"}[c["op"]]
        return f"`{c['signal']}` {op} {c['value']}"
    return f"`{c['indication']}` is {'on' if c['eq'] else 'off'}"


def _step_md(n: str, s: dict) -> list[str]:
    out = [f"{n}. **{s.get('text', '')}**"]
    if "do" in s and s["do"]:
        acts = ", ".join(f"`{k}` = {str(v).lower() if isinstance(v, bool) else v}"
                         for k, v in s["do"].items())
        out.append(f"   - Action: {acts}")
    if s.get("wait_for"):
        out.append("   - Expect within " + f"{s['within']:g} s: "
                   + "; ".join(_cond_md(c) for c in s["wait_for"])
                   + (f". Otherwise go to *{s['on_timeout']['goto']}*."
                      if "on_timeout" in s else "."))
    if "hold" in s:
        out.append(f"   - Wait {s['hold']:g} s, then confirm: "
                   + ("; ".join(_cond_md(c) for c in s.get("check", [])) or "nothing")
                   + (f". Otherwise go to *{s['on_fail']['goto']}*." if "on_fail" in s else "."))
    if "trim" in s:
        t = s["trim"]
        out.append(f"   - Move `{t['key']}` by −{t['gain']:g} MW per Hz of error (at most "
                   f"{t['max_step']:g} MW per move, {t['settle_s']:g} s apart, up to "
                   f"{t['max_moves']} moves) until `{t['signal']}` is within "
                   f"{t['target']:g} ± {t['deadband']:g} Hz.")
    if s.get("ack_active"):
        out.append("   - `alarm.ack` each window that is flashing, one at a time.")
    return out


def _optional_procedures(options=OPTIONS) -> dict:
    base = load_procedures()
    return {k: v for k, v in load_procedures(options=options).items() if k not in base}


def block_procedures(procedures=None) -> str:
    out = []
    for pid, proc in sorted((load_procedures() if procedures is None else procedures).items()):
        names = {k: f"<{k}>" for k in proc.params}
        d = proc.filled(names)
        out.append(f"### {pid} — {d['title']}\n")
        out.append(d.get("purpose", "").strip() + "\n")
        if proc.params:
            eg = {k: f"`{v}`" if isinstance(v, str) else v for k, v in proc.params.items()}
            out.append("Parameters: " + ", ".join(f"`<{k}>` (e.g. {v})"
                                                   for k, v in eg.items()) + ".\n")
        if d.get("applies_when"):
            out.append("**Applies when:** " + "; ".join(_cond_md(c) for c in d["applies_when"])
                       + ".\n")
        lines = []
        for i, s in enumerate(d["steps"], 1):
            lines += _step_md(str(i), s)
        out.append("**Steps**\n\n" + "\n".join(lines) + "\n")
        cont = d.get("contingencies") or {}
        if cont:
            cl = []
            for cid, s in cont.items():
                cl.append(f"- *{cid}*: {s.get('text', '')}"
                          + (" Action: " + ", ".join(f"`{k}`" for k in s.get("do", {}))
                             if s.get("do") else "")
                          + f" Outcome: {s.get('outcome', 'aborted')}.")
            out.append("**Contingencies**\n\n" + "\n".join(cl) + "\n")
    return "\n".join(out)


def block_arp(cid: str) -> str:
    """One-line generated header for an alarm-response section."""
    c = next((c for c in load_protection_table().conditions if c.id == cid), None)
    if c is None:
        raise KeyError(f"arp_{cid}: no such protection condition")
    acts = _actions_text(c)
    return (f"**Window:** {' / '.join(c.label)} · **Condition:** {_cond_text(c)} for "
            f"{_g(c.delay)} s · **Reads:** {_CHANNEL_WORDS[c.channel]} · "
            f"**Latching:** {'yes' if c.latching else 'no'} · "
            f"**Automatic action:** {acts}\n")


BLOCKS = {
    "design_point": block_design_point, "equipment": block_equipment,
    "instruments": block_instruments, "local": block_local, "actions": block_actions,
    "loops": block_loops,
    "protection": block_protection, "procedures": block_procedures,
    "opt_equipment": block_opt_equipment,
    "opt_instruments": lambda: block_instruments(_opt_specs(OPTIONS)),
    "opt_actions": lambda: block_actions(_opt_acts(OPTIONS)),
    "opt_protection": lambda: block_protection(_optional_conditions()),
    "opt_procedures": lambda: block_procedures(_optional_procedures()),
    "rb_equipment": block_rb_equipment,
    "rb_instruments": lambda: block_instruments(_opt_specs(REBOILER)),
    "rb_actions": lambda: block_actions(_opt_acts(REBOILER)),
    "rb_protection": lambda: block_protection(_optional_conditions(REBOILER)),
    "rb_procedures": lambda: block_procedures(_optional_procedures(REBOILER)),
    "sp_equipment": block_sp_equipment,
    "sp_instruments": lambda: block_instruments(_opt_specs(STEAM_PUMP)),
    "sp_actions": lambda: block_actions(_opt_acts(STEAM_PUMP)),
    "sp_protection": lambda: block_protection(_optional_conditions(STEAM_PUMP)),
    "sp_procedures": lambda: block_procedures(       # a changed NOP-02, not a new one
        {k: v for k, v in load_procedures(options=STEAM_PUMP).items() if "section" in v.raw}),
}


def render_file(text: str, cache: dict) -> str:
    def sub(m):
        name = m.group(2)
        if name not in cache:
            if name.startswith("arp_"):
                cache[name] = block_arp(name[len("arp_"):])
            elif name in BLOCKS:
                cache[name] = BLOCKS[name]()
            else:
                raise KeyError(f"unknown generated block {name!r}")
        return m.group(1) + cache[name] + m.group(4)
    return BLOCK.sub(sub, text)


def stale_files() -> dict[Path, str]:
    """{path: regenerated text} for every manual file whose blocks are stale."""
    cache: dict = {}
    out = {}
    for p in sorted(MANUAL.glob("*.md")):
        old = p.read_text()
        new = render_file(old, cache)
        if new != old:
            out[p] = new
    return out


def main() -> None:
    stale = stale_files()
    if "--check" in sys.argv:
        for p in stale:
            print(f"stale: {p.relative_to(ROOT)}")
        sys.exit(1 if stale else 0)
    for p, text in stale.items():
        p.write_text(text)
        print(f"wrote {p.relative_to(ROOT)}")
    if not stale:
        print("manual up to date")


if __name__ == "__main__":
    main()

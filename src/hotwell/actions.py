"""Action schema and validation — the panel's switch list and the agent's
tool surface in later phases. Boring and explicit by design.

An action submission is a flat dict of namespaced keys. Invalid commands are
rejected-and-recorded (never raise mid-run). Validity depends on current
discrete state and loop modes; see each entry's `validity` note.
"""
from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ActionSpec:
    """One action key: type, bounds, and the validity condition (documentation
    string; enforcement lives in the simulator's apply-actions step)."""

    key: str
    kind: str        # 'bool' | 'float' | 'str'
    lo: float | None
    hi: float | None
    description: str
    validity: str


ACTION_SCHEMA: tuple[ActionSpec, ...] = tuple(
    [ActionSpec(f"{p}.start", "bool", None, None,
                f"start pump {p.upper()}",
                "pump stopped, start not inhibited, bus energized")
     for p in ("cp1", "cp2", "fp1", "fp2")]
    + [ActionSpec(f"{p}.stop", "bool", None, None,
                  f"stop pump {p.upper()}",
                  "pump starting or running")
       for p in ("cp1", "cp2", "fp1", "fp2")]
    + [
        ActionSpec("governor.load_ref_mw", "float", 0.0, 75.0,
                   "governor load reference [MW]", "always (clamped to bounds)"),
        ActionSpec("loads.nonvital.connect", "bool", None, None,
                   "connect/shed the non-vital load block", "bus energized"),
        ActionSpec("loop.drum_level.mode", "str", None, None,
                   "drum level loop auto|manual", "always"),
        ActionSpec("loop.drum_pressure.mode", "str", None, None,
                   "drum pressure loop auto|manual", "always"),
        ActionSpec("loop.da_level.mode", "str", None, None,
                   "DA level loop auto|manual", "always"),
        ActionSpec("fw_valve.manual_cmd", "float", 0.0, 1.0,
                   "feed reg valve manual command", "drum_level loop in manual"),
        ActionSpec("firing.manual_cmd", "float", 0.0, 1.0,
                   "firing manual command", "drum_pressure loop in manual, no MFT"),
        ActionSpec("da_lcv.manual_cmd", "float", 0.0, 1.0,
                   "DA level control valve manual command", "da_level loop in manual"),
        # 0.4.0 M5b
        ActionSpec("loop.hotwell_level.mode", "str", None, None,
                   "hotwell level (makeup) loop auto|manual", "always"),
        ActionSpec("makeup_valve.manual_cmd", "float", 0.0, 1.0,
                   "makeup valve manual command", "hotwell_level loop in manual"),
        # hotwell spill valve (CP discharge -> CST)
        ActionSpec("loop.hotwell_spill.mode", "str", None, None,
                   "hotwell level (spill) loop auto|manual", "always"),
        ActionSpec("spill_valve.manual_cmd", "float", 0.0, 1.0,
                   "spill valve manual command", "hotwell_spill loop in manual"),
        ActionSpec("alarm.ack", "str", None, None,
                   "acknowledge an active alarm by id", "alarm active"),
        ActionSpec("trips.reset", "bool", None, None,
                   "reset latched trips whose condition has cleared", "always"),
        # 0.2.0: the covered manual-trip pushbuttons every real board carries.
        # Effect is identical to the corresponding protective action (they call
        # the same simulator methods); first-out records MANUAL_*.
        ActionSpec("trips.manual_mft", "bool", None, None,
                   "manual master fuel trip pushbutton (covered guard)",
                   "MFT not already latched"),
        ActionSpec("trips.manual_turbine", "bool", None, None,
                   "manual turbine trip pushbutton (covered guard)",
                   "turbine not already tripped"),
    ]
)

#: Actions that come with optional equipment: config section -> its actions.
#: ACTION_SCHEMA stays the list of the plant without options.
OPTIONAL_ACTIONS: dict[str, tuple[ActionSpec, ...]] = {
    "solar": (
        ActionSpec("solar.limit_mw", "float", 0.0, 40.0,
                   "highest solar output the inverter may deliver [MW]", "always"),
        ActionSpec("solar.connect", "bool", None, None,
                   "connect/disconnect the solar field", "bus energized"),
    ),
    "battery": (
        ActionSpec("loop.battery.mode", "str", None, None,
                   "battery controller auto|manual", "always"),
        ActionSpec("battery.gen_target_mw", "float", 0.0, 75.0,
                   "generator output the battery holds in auto [MW]", "always"),
        ActionSpec("battery.power_mw", "float", -30.0, 30.0,
                   "battery power, + = discharging [MW]", "battery loop in manual"),
        ActionSpec("battery.connect", "bool", None, None,
                   "connect/disconnect the battery", "bus energized"),
    ),
    "reboiler": (
        ActionSpec("reboiler.open", "bool", None, None,
                   "open/shut the reboiler supply trip valve",
                   "shut: always; open: bus energized, no reboiler trip latched"),
        ActionSpec("reboiler.heat_limit_mw", "float", 0.0, 15.0,
                   "highest heat to the reboiler [MW]", "always"),
        ActionSpec("loop.reboiler_pressure.mode", "str", None, None,
                   "heating pressure (supply valve) loop auto|manual", "always"),
        ActionSpec("reboiler_valve.manual_cmd", "float", 0.0, 1.0,
                   "reboiler supply valve manual command", "reboiler_pressure loop in manual"),
        ActionSpec("loop.reboiler_level.mode", "str", None, None,
                   "reboiler drain tank level loop auto|manual", "always"),
        ActionSpec("reboiler_drain.manual_cmd", "float", 0.0, 1.0,
                   "reboiler drain valve manual command", "reboiler_level loop in manual"),
    ),
    "steam_pump": (
        ActionSpec("fp2.speed", "float", 0.9, 1.05,
                   "FP-2 speed, fraction of rated", "always"),
        ActionSpec("loop.fp2_speed.mode", "str", None, None,
                   "FP-2 speed (steam control valve) loop auto|manual", "always"),
        ActionSpec("fp2_valve.manual_cmd", "float", 0.0, 1.0,
                   "FP-2 steam control valve manual command", "fp2_speed loop in manual"),
    ),
}

_SCHEMA_BY_KEY = {s.key: s for s in ACTION_SCHEMA}
#: action key -> config section of the optional equipment it belongs to
OPTIONAL_SECTION = {s.key: sec for sec, specs in OPTIONAL_ACTIONS.items() for s in specs}
_SCHEMA_BY_KEY.update((s.key, s) for specs in OPTIONAL_ACTIONS.values() for s in specs)


def check_schema(key: str, value) -> str | None:
    """Static (state-free) validation; returns a rejection reason or None."""
    spec = _SCHEMA_BY_KEY.get(key)
    if spec is None:
        return f"unknown action key: {key}"
    if spec.kind == "bool" and not isinstance(value, bool):
        return f"{key}: expected bool, got {type(value).__name__}"
    if spec.kind == "float":
        if not isinstance(value, (int, float)) or isinstance(value, bool):
            return f"{key}: expected number, got {type(value).__name__}"
        if spec.lo is not None and not (spec.lo <= value <= spec.hi):
            return f"{key}: {value} outside [{spec.lo}, {spec.hi}]"
    if spec.kind == "str" and not isinstance(value, str):
        return f"{key}: expected str, got {type(value).__name__}"
    if key.startswith("loop.") and value not in ("auto", "manual"):
        return f"{key}: mode must be 'auto' or 'manual'"
    return None

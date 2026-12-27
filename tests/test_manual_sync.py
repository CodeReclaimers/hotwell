"""0.4.0 M7: the manual can't drift from the code.

Gates: generated blocks are current; every protection window has an
alarm-response section and vice versa; every procedure is rendered; every
backticked name in the prose is a real contract name (or an existing repo
path); every `<!-- src: path::Symbol -->` provenance comment names a symbol
that exists; units cover every instrument exactly; and the manual never names
the simulator's fault-injection events (answer-key hygiene)."""
import importlib.util
import re
import sys
from pathlib import Path

import pytest

from hotwell.actions import ACTION_SCHEMA, OPTIONAL_ACTIONS
from hotwell.faults import PLANT_FAULT_TYPES
from hotwell.local import LOCAL_SPEC
from hotwell.plant import load_config
from hotwell.procedures import load_procedures
from hotwell.protection.tables import load_protection_table
from hotwell.scenario import EVENT_TYPES
from hotwell.sensors import OBSERVATION_SPEC, OPTIONAL_INSTRUMENTS
from hotwell.simulator import Simulator
from hotwell.units import INSTRUMENT_UNITS

ROOT = Path(__file__).resolve().parents[1]
MANUAL = ROOT / "docs" / "manual"
_spec = importlib.util.spec_from_file_location("gen_manual", ROOT / "scripts" / "gen_manual.py")
gen_manual = importlib.util.module_from_spec(_spec)
sys.modules["gen_manual"] = gen_manual
_spec.loader.exec_module(gen_manual)

COMMENT = re.compile(r"<!--.*?-->", re.S)
TICKS = re.compile(r"`([^`\n]+)`")


def _texts() -> dict[str, str]:
    return {p.name: p.read_text() for p in sorted(MANUAL.glob("*.md"))}


def _known_names() -> set[str]:
    sim = Simulator(load_config(), seed=0)
    sim.initialize_steady_state(60.0)
    names = {s.name for s in OBSERVATION_SPEC} | {a.key for a in ACTION_SCHEMA}
    names |= {c.id for c in load_protection_table().conditions}
    names |= {s.name for s in LOCAL_SPEC} | {s.truth for s in LOCAL_SPEC}
    names |= {"Simulator.read_local", "Aux"}
    names |= set(sim._indications())
    names |= set(load_procedures())
    # optional equipment (chapter 09)
    names |= {s.name for specs in OPTIONAL_INSTRUMENTS.values() for s in specs}
    names |= {a.key for specs in OPTIONAL_ACTIONS.values() for a in specs}
    names |= {c.id for c in load_protection_table(options=OPTIONAL_ACTIONS).conditions}
    names |= set(load_procedures(options=OPTIONAL_ACTIONS))
    names |= {"solar_connected", "battery_connected", "<target_mw>"}
    names |= {"reboiler_open", "heat_limited", "REBOILER_TRIP:bus_dead"}   # chapter 10
    names |= {"cp1", "cp2", "fp1", "fp2", "<from>", "<to>"}            # pump names, params
    names |= {"CP1_TRIP:overload", "MANUAL_MFT", "MANUAL_TURBINE_TRIP"}  # first-out labels
    return names


def test_generated_blocks_are_current():
    stale = gen_manual.stale_files()
    print(f"\nmanual files: {sorted(_texts())}; stale: {[p.name for p in stale]}")
    assert not stale, "run: python scripts/gen_manual.py"


def test_every_window_has_an_alarm_response_section_and_vice_versa():
    text = _texts()["06-alarm-response.md"]
    ids = {c.id for c in load_protection_table().conditions}
    sections = set(re.findall(r"^## (\w+)$", text, re.M))
    blocks = set(re.findall(r"<!-- BEGIN GENERATED: arp_(\w+) -->", text))
    print(f"\n{len(ids)} windows; sections missing {sorted(ids - sections)}; "
          f"stray {sorted(sections - ids)}; arp blocks missing {sorted(ids - blocks)}")
    assert sections == ids
    assert blocks == ids


OPTIONAL_CHAPTERS = {"09-solar-and-battery.md": ("solar", "battery"),
                     "10-reboiler.md": ("reboiler",),
                     "11-steam-driven-feed-pump.md": ("steam_pump",)}


def test_every_option_has_a_chapter():
    assert {o for opts in OPTIONAL_CHAPTERS.values() for o in opts} == set(OPTIONAL_ACTIONS)


@pytest.mark.parametrize("chapter", OPTIONAL_CHAPTERS)
def test_optional_windows_and_procedures_are_in_their_chapter_only(chapter):
    texts, options = _texts(), OPTIONAL_CHAPTERS[chapter]
    ch = texts.pop(chapter)
    ids = ({c.id for c in load_protection_table(options=options).conditions}
           - {c.id for c in load_protection_table().conditions})
    assert ids and all(re.search(rf"^### {i}$", ch, re.M) for i in ids), ids
    for pid in set(load_procedures(options=options)) - set(load_procedures()):
        assert f"### {pid} —" in ch
        assert all(f"### {pid} —" not in t for t in texts.values())


def test_every_procedure_is_rendered():
    text = _texts()["05-normal-procedures.md"]
    for pid in load_procedures():
        assert f"### {pid} —" in text, pid


def test_backticked_names_are_real():
    known = _known_names()
    allow = {"path::Symbol"}   # 00-index explains the provenance-comment format
    bad = []
    for name, text in _texts().items():
        for tok in TICKS.findall(COMMENT.sub("", text)):
            if tok in known or tok in allow:
                continue
            if "<from>" in tok or "<to>" in tok:
                # a procedure template: valid if it resolves for some pump pair
                pairs = [("cp1", "cp2"), ("fp1", "fp2")]
                if any(tok.replace("<from>", a).replace("<to>", b) in known for a, b in pairs):
                    continue
            if "/" in tok and (ROOT / tok.rstrip("/")).exists():
                continue
            bad.append((name, tok))
    print(f"\nunknown backticked names: {bad}")
    assert not bad


def test_provenance_comments_name_existing_symbols():
    bad, n = [], 0
    for name, text in _texts().items():
        for m in re.finditer(r"<!-- src: (\S+?)(?:::(\w+(?:\.\w+)?))?[ ]?(?:\(.*?\))? -->", text):
            n += 1
            path, sym = ROOT / m.group(1), m.group(2)
            if not path.exists():
                bad.append((name, m.group(1), "missing file"))
                continue
            if sym:
                src = path.read_text()
                parts = sym.split(".")
                pats = [rf"^\s*(class|def) {re.escape(p)}\b" for p in parts]
                if not all(re.search(pt, src, re.M) for pt in pats):
                    bad.append((name, m.group(1), sym))
    print(f"\n{n} provenance comments; bad {bad}")
    assert n > 20
    assert not bad


def test_units_cover_every_instrument_exactly():
    assert set(INSTRUMENT_UNITS) == {s.name for s in OBSERVATION_SPEC}


def test_manual_does_not_name_fault_injection_events():
    """Answer-key hygiene (plan M7): abnormal procedures are symptom-based and
    don't enumerate the simulator's fault library."""
    events = {e for e in (EVENT_TYPES | PLANT_FAULT_TYPES) if "_" in e}
    hits = [(name, e) for name, text in _texts().items() for e in events
            if re.search(rf"\b{re.escape(e)}\b", text)]
    print(f"\nfault-event names checked {sorted(events)}; found {hits}")
    assert not hits

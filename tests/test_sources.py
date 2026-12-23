"""The catalog sources on small, hand-made inputs (no facility data needed)."""

import json

from pvscope.sources.dt4acc_setup import catalog_from_dt4acc
from pvscope.sources.mml_ao import catalog_from_ao

AO = {
    "BPMx": {
        "FamilyName": "BPMx",
        "MemberOf": ["BPM", "BPMx"],
        "DeviceList": [[1, 1], [1, 2]],
        "Monitor": {"ChannelNames": ["BPMZ1K1RP:rdX", "BPMZ2K1RP:rdX"], "HWUnits": "mm"},
    },
    "BPMy": {
        "FamilyName": "BPMy",
        "MemberOf": ["BPM", "BPMy"],
        "DeviceList": [[1, 1], [1, 2]],
        "Monitor": {"ChannelNames": ["BPMZ1K1RP:rdY", "BPMZ2K1RP:rdY"]},
    },
    "Q1": {
        "MemberOf": ["QF", "QUAD", "Magnet"],
        "DeviceList": [[1, 1], [1, 2]],
        "CommonNames": ["Q1M1K1RP", "Q1M2K1RP"],
        "Sectors": ["K1", "K1"],
        "Setpoint": {"ChannelNames": ["Q1P1K1RP:setCur", "Q1P2K1RP:setCur"], "HWUnits": "Ampere", "Range": [[0, 60], [0, 60]]},
        "Monitor": {"ChannelNames": ["Q1P1K1RP:rdCur", "Q1P2K1RP:rdCur"]},
    },
    # KIT style: one supply for the whole family, no CommonNames
    "Q2": {
        "MemberOf": ["QD", "QUAD", "Magnet"],
        "DeviceList": [[1, 1], [2, 1]],
        "Setpoint": {"ChannelNames": ["A:SR:PS:MQ2-01:Current:Setpoint"] * 2},
    },
    # one device, squeezed by MATLAB: DeviceList [1, 1], ChannelNames a string
    "RF": {"MemberOf": "RF", "DeviceList": [1, 1], "Setpoint": {"ChannelNames": "MCLKHGP:setFrq"}},
    "GeV": {"DeviceList": [1, 1]},
}


def test_ao_families_types_and_bpm_planes():
    cat = catalog_from_ao(AO, "test")
    by_name = {d.name: d for d in cat.devices}

    q = by_name["Q1M2K1RP"]
    assert q.type == "quadrupole" and q.family == "Q1" and q.sector == "K1" and q.index == (1, 2)
    assert [(c.role, c.pv, c.settable) for c in q.channels] == [
        ("Setpoint", "Q1P2K1RP:setCur", True),
        ("Monitor", "Q1P2K1RP:rdCur", False),
    ]
    assert q.channel("Setpoint").range == (0.0, 60.0)

    bpms = [d for d in cat.devices if d.type == "bpm"]
    assert len(bpms) == 2  # x and y merged into one device each
    assert {c.role: c.pv for c in bpms[0].channels} == {"x": "BPMZ1K1RP:rdX", "y": "BPMZ1K1RP:rdY"}

    # shared supply: names fall back to family(sector,child), still unique
    assert {d.name for d in cat.devices if d.family == "Q2"} == {"Q2(1,1)", "Q2(2,1)"}
    assert by_name["MCLKHGP"].type == "rf"
    assert "GeV" not in {d.family for d in cat.devices}


def test_dt4acc_setup_marks_twin_only_and_bpms(tmp_path):
    setup = [
        {"type": "Quadrupole", "name": "Q1M2D1R", "pc": "Q1PDR"},
        {"type": "Steerer", "name": "VS2M1T1R", "pc": "VS2P1T1R"},
    ]
    lattice = {"elements": [{"FamName": "D", "Length": 1.5}, {"FamName": "BPMZ5D1R", "Length": 0.0}]}
    (tmp_path / "setup.json").write_text(json.dumps(setup))
    (tmp_path / "lat.json").write_text(json.dumps(lattice))

    cat = catalog_from_dt4acc("bessyii", tmp_path / "setup.json", tmp_path / "lat.json")
    q, vs, bpm = cat.devices
    assert (q.family, q.sector, q.channel("setpoint").pv) == ("Q1", "D1", "Q1PDR:set")
    assert q.channel("Cm:set").exists_on == "twin" and q.channel("Cm:set").settable
    assert vs.type == "vertical_steerer" and vs.sector == "T1"
    assert bpm.type == "bpm" and bpm.position == 1.5 and bpm.channels[0].exists_on == "similar"

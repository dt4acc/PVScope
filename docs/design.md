# Design notes: an EPICS device and PV tool after Jive

Where this project comes from: the brainstorming of 2026-12-23, the
findings it was built on, and what is open. Read this before changing direction.

## 1. The idea

Jive (Tango, <https://gitlab.com/tango-controls/jive>) lets operators see every device of
the control system, twin or machine, in one tree, with its properties and live
attributes. EPICS has nothing like it. The goal: the same for EPICS, inspired by Jive's
front end, built for EPICS' own concepts (records, fields, CA / PVA), for the dt4acc twins
and the machines they mirror.

## 2. Why not a fork of Jive

Looked at a checkout of Jive (`master`, `b867833`): about 33k lines of Java in 79 files,
41 of which import the Tango API directly (`Database`, `DeviceProxy`, `DevFailed`, …);
no backend layer to swap. Most features are Tango database concepts with no EPICS
counterpart (servers / classes, device and class properties, polling and event
configuration, starting servers, DbDiff). What carries over is the shell: tree, search,
navigation, tables, live values, writes, trends. Fork rejected: rewrite, inspired by Jive.

## 3. Jive concepts in EPICS

| Jive (Tango) | EPICS |
|---|---|
| Tango database (registry) | none: a catalog built from sources (MML AO, dt4acc, later ChannelFinder, Archiver, IOC dumps, a facility catalog) |
| server / class / device trees | IOC / record type / record, or trees from the catalog (type, family, sector) |
| device properties | record fields (`DESC`, `EGU`, `SCAN`, `INP`, `OUT`, limits, …), read as `PV.FIELD` |
| attribute panel | live value + alarm severity (CA / PVA monitor) |
| attribute config | `DBR_CTRL`: units, precision, display / control / alarm limits |
| server info | `cainfo`: IOC host, access rights; iocStats PVs |
| test device | write (caput) with confirmation |

Beyond Jive: twin and machine side by side (a dt4acc twin serves machine PVs under a
prefix), and following record links (`INP` / `OUT` / `FLNK`) as Phoebus' PV Tree does.

## 4. Existing EPICS tools looked at

* **Phoebus PV Tree**: the input-link tree of *one* PV (debugging), not a list of all PVs.
* **ChannelFinder** + Phoebus **Channel Tree / Channel Table**: the closest to a registry
  and a Jive tree, if a facility runs ChannelFinder (and RecSync). A later source.
* `pvlist` (PVA servers only, a flat list), IOC `dbl`, Taurus (`tango:` and `epics:`
  schemes, weak support for exploring EPICS).

## 5. Where device information comes from

**The catalog is the core.** BESSY II has a rich one, the *BESSY II PV catalog*
(internal), parsed by the BESSY naming convention
(`member·index·famslot·ordinal·section·domain`, e.g. `Q3M1D1R`), with `DESC`, sector,
family, device type, IOC, mined from IOC dumps, control room panels, alarm / archive
configs and live CA reads. Its schema (device, type, family, sector, IOC, description) is
general; its parser is BESSY / MLS specific.

Other facilities, compared on their twins (2026-12-23):

| | BESSY II | MLS | KIT (KARA) | ALS |
|---|---|---|---|---|
| supply PV | `Q3PD1R:set` / `:rdbk` | `Q1P2K1RP:setCur` / `:rdCur` | `A:SR:PS:MQ1-01:Current:Setpoint` / `:Readback` | `SR07C___QD1____AC00` / `…AM00` |
| BPM PV | `BPMZ…R:signal:sa:X` (twin) | `BPMZ5K1RP:rdX` (MML), `:signal:sa:X` (twin) | `A:SR-S1:BPM:01:SA:X` | `SR01C:BPM2:SA:X`, `SR01S___IBPM2X_AM02` |
| naming | concatenated, HZB convention | same convention | `:` hierarchy | fixed-width legacy 20 chars, and newer `:` names |

So: one name parser does not fit all. What every facility has is **MML's AO**: families,
`DeviceList` (`[sector, child]`), `CommonNames`, channel names of `Setpoint`, `Monitor` and
other sub-fields, units and ranges. Its limit: mostly physics devices (ALS' AO also holds
vacuum gauges / pumps, scrapers, IDs). BESSY II's AO is not in our MML copy, so BESSY II
comes from the twin's own device database.

**Decision (2026-12-23): prototype for physics devices only, from the AO** (and dt4acc
for BESSY II). Talk with users, find the sources for the rest, extend later.

## 6. Twin and machine

A twin serves machine PVs under its prefix (`<DT4ACC_PREFIX>:<machine name>`), but:

* it serves a small part of the machine's PVs (only those of the physics devices);
* it has PVs of its own (`<magnet>:Cm:set`, `beam:orbit:*`, `beam:twiss:*`, `TBT:*`,
  `noise:*`, …);
* some PVs are its own version of a machine PV (*similar*; MLS BPMs: MML `rdX`, twin
  `signal:sa:X`).

Each channel carries `exists_on`: `both`, `similar` or `twin`. This answers the
2026-09-30 workshop request "mark clearly PVs which are only provided by the twin".

First check against the running MLS twin: 439 of the catalog's 584 PVs answer; missing
are exactly the twin's "not yet" list (octupoles, skew quadrupoles, dipole supply) plus
MML's BPM names (`rdX` / `rdY`) and `PAHRP:setVoltCav`. PVScope doubles as a coverage
check of a twin against MML.

## 7. Architecture (prototype)

```
sources/            -> model.Catalog (Device, Channel)  -> gui (trees, device panel)
  mml_ao.py   AO .json / .mat                                 live.LiveCA (aioca thread
  dt4acc_setup.py  dt4acc accelerator_setup.json + lattice       -> Qt signals)
facilities.py   facility -> source + default file + twin-only channels
```

* PyQt5 + aioca (both were installed already); aioca runs on its own asyncio loop in a
  thread, results come back as queued Qt signals.
* Qt sets the user's locale: under `de_DE` libca cannot parse `EPICS_CA_CONN_TMO=30.0`;
  `LC_NUMERIC` is reset to `C` after the `QApplication` is made.

## 8. Added 2026-12-23 (second round)

* **PVA** (p4p, `live_pva.py`): channels carry `protocol` (`ca`, `pva`, `ca+pva`); the
  twin's CA+PVA records are read over the chosen protocol, PVA-only structures always
  over PVA, the machine over CA. NTTable shown as a table.
* **Supplies** as devices of their own (`Catalog.supplies`, `Catalog.driven`), from the
  magnets' `supply`: dt4acc's `pc`, or for the AO the name the Setpoint / Monitor
  channels share. BESSY II 195 supplies (S1PR, S2PDR, S2PTR, Q1PDR, … drive 16 magnets
  each), MLS 66, KIT 53 (MB-01 drives all 16 bends), ALS 377.
* **Links and history after Jive**: Jive turns device names in tables into links
  (`JiveTable` → `MainPanel.goToDeviceNode`: select in the device tree, switch the tab)
  and keeps (tree, path) history in `NavManager` for back / forward. Here: links in the
  device header (magnet ↔ supply ↔ sibling magnets), double click on a supply row, and
  a history of device names, each shown in the tree that has it.
* **Virtual devices** from the twin's `pv_list.md` (rows with concrete names).

## 9. Open

* sources for non-physics devices: ChannelFinder? Archiver Appliance? the BESSY II PV
  catalog (as a source for BESSY II / MLS)? IOC dumps at KIT and ALS? Ask the users.
* twin and machine on different CA networks (one CA context per process now).
* MLS BPM sectors come out as "Sector 1" (MML's BPM family has no `Sectors`), magnets as
  `K1`; KIT and ALS device names fall back to `family(sector,child)` where MML has no
  `CommonNames` and the supply is shared.
* MAX IV's AO names Tango attributes: a Tango backend?
* trends (with Archiver history), record link following, IOC view (from `cainfo` host),
  navigation history, writing to the machine (access security, confirmation, audit).

## 10. What is served is the truth (decision 2026-12-23)

Running (a discovered twin): PVScope shows what is served, nothing else. The facility
catalog is knowledge to arrange the served PVs (device, type, family, sector, supply),
not the list of what exists; served PVs it does not place go under the device their name
starts with, or into `other`; the Names tab shows every served PV by its name parts.
Offline: the catalog alone, for designing and planning. Start: `pvscope` searches the
network (PVA server discovery + channel lists via `pvlist`), groups by prefix, recognises
the facility, opens twins over PVA (CA reaches only one of several servers on a host
with a unicast address list).

## 11. Name (decision 2026-12-23)

**PVScope** (package and command `pvscope`). Jive's name is no acronym: the J of the
ESRF Java tools and a dance, like Tango. PVScope says what this one does instead: look at
PVs, twin or machine, live, with plots. Not "EPICS Jive" / `pvjive`: it would read as an
official port of Jive. Free on PyPI when chosen.

## 12. Family table, twin against machine (2026-12-26)

* A group node of a tree (type, family, sector, supplies of a type) shows its devices in
  one table (`gui/family_table.py`; the logic without Qt in `compare.py`). It only reads.
* Twin and machine are compared under the same PV name. Open: a twin PV standing for a
  machine PV of another name (MLS BPMs: `signal:sa:X` for MML's `rdX`) is not paired; that
  needs a mapping, with units and sign checked with the facility.

## 13. Setpoint files, changes of many devices, write log (2026-12-26)

After a second look at Jive: *Save server data* / *Check property file*, *Multiple Test
Device*, its confirmation of multiple changes, the test panel's console, context menus,
wildcard filters, `-d` / `-r`.

* `setpoints.py` (logic), `gui/setpoint_dialogs.py`, `gui/writes.py`. **Every write goes
  through `writes.Writer`**: one confirmation, one queue (in order, given up after 3
  failures in a row), one log. It refuses names not under the twin's prefix.
* **Only supply-side setpoints are saved** (settable, and not twin only). Measured on the
  MLS twin: after a supply change `<magnet>:Cm:setCur` keeps its old value while
  `Cm:rdCur` follows; `im:I` reads 0 at full strength. Written back they would overwrite
  the magnets. For the same reason such PVs can be set, not added to or scaled.
* Consequence, open: a magnet changed through `Cm:set` is not seen by the comparison, and
  writing the supply's unchanged setpoint does not undo it.
* Not taken from Jive: server control, wizards, polling / events, editing record limits.
  Later: PVs by IOC host, reverse record links ("find usage"), history (needs the Archiver).

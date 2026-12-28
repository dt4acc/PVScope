# Design notes

Why PVScope exists, how it is put together, and what is still open. If you want to change
the direction of the project, start here.

## 1. Why PVScope

An accelerator has hundreds of magnets, power supplies and beam position monitors, and
thousands of PVs behind them. EPICS lets you read any PV, as long as you already know its
name. It does not tell you which devices there are, or which PVs belong to which device.

With the dt4acc twins there is a second question. A twin serves PVs like the machine it
mirrors, but not all of them, and it adds some of its own. Is this PV on the machine too?
Do the two agree?

PVScope starts from the devices instead of the PV names. It finds the twins that are
running, arranges what they serve into trees of devices, and shows each device with its
live values, record fields, plots and setpoints. The machine's values can be put next to
the twin's.

## 2. What other EPICS tools do

There are good tools already, and PVScope does not try to replace them:

* **Phoebus PV Tree** follows the input links of *one* PV. That is what you want when you
  ask why a record has the value it has, but you need the PV name first.
* **ChannelFinder**, with Phoebus' **Channel Tree** and **Channel Table**, comes closest: a
  searchable directory of channels with properties and tags. It needs a facility that runs
  the service and keeps it filled (RecSync). Where that exists, it would be a good source
  for PVScope.
* **`pvlist`** lists the PVs of a PV Access server, and `dbl` those of an IOC. Both give a
  flat list of names. PVScope uses `pvlist` to find running twins.
* **Taurus** can show EPICS PVs, but offers little help in finding them.

What we missed was a tool that knows about devices, needs no extra service, and can tell
twin and machine apart.

## 3. Where the information comes from

EPICS has no central list of devices, so PVScope puts the picture together:

| What you want to know | Where it comes from |
|---|---|
| which devices there are, and how they belong together | a *catalog* built from facility data (section 4) |
| what a twin serves right now | PV Access discovery and `pvlist` |
| value, time and alarm | a CA or PVA monitor |
| units, precision, limits | the control data sent with the value |
| description, scan, links | record fields, read as `PV.FIELD` |
| which server a PV comes from, access rights | channel info, as `cainfo` shows it |

## 4. The catalog

The catalog is the core of PVScope: devices with their type, family, sector, power supply
and channels.

The obvious idea is to read all this from the PV names. That works at one facility, but
not across several:

| | BESSY II | MLS | KIT (KARA) | ALS |
|---|---|---|---|---|
| supply PV | `Q3PD1R:set` / `:rdbk` | `Q1P2K1RP:setCur` / `:rdCur` | `A:SR:PS:MQ1-01:Current:Setpoint` / `:Readback` | `SR07C___QD1____AC00` / `…AM00` |
| BPM PV | `BPMZ…R:signal:sa:X` (twin) | `BPMZ5K1RP:rdX` (MML), `:signal:sa:X` (twin) | `A:SR-S1:BPM:01:SA:X` | `SR01C:BPM2:SA:X`, `SR01S___IBPM2X_AM02` |
| naming | concatenated, HZB convention | same convention | `:` hierarchy | fixed-width legacy 20 chars, and newer `:` names |

What these facilities do share is MATLAB Middle Layer (MML). Its accelerator object (AO)
lists the families, the devices as `[sector, child]`, their common names, and the channels
for setpoint and monitor with units and ranges. So MLS, KIT and ALS are read from their
AO. We have no AO for BESSY II; its catalog comes from the twin's own device database in
dt4acc.

An AO mostly covers physics devices, and so does PVScope for now. That is deliberate: it
is enough to be useful, and the users should help decide what comes next. More devices
should come from new sources, not from special cases in the GUI.

One candidate is the internal *BESSY II PV catalog*, collected from IOC dumps, control
room panels, alarm and archiver configurations and live reads. Its structure (device,
type, family, sector, IOC, description) is general, but its name parser is specific to
BESSY II and MLS.

### What is served is the truth

When a twin is running, PVScope shows what it serves and nothing else. The catalog only
helps to arrange it. A PV the catalog does not know is not hidden: it goes under the
device its name starts with, or under *other*. The *Names* tab shows every served PV by
the parts of its name.

Without a twin, PVScope shows the catalog alone, which is useful for planning.

### Supplies are devices too

One power supply often drives many magnets, so supplies have their own entries, linked to
their magnets in both directions. BESSY II has 195 of them, some driving 16 magnets each;
MLS has 66, KIT 53 (one drives all 16 bends) and ALS 377. The link comes from dt4acc's
`pc` entry or, for an AO, from the name that the setpoint and monitor channels share.

## 5. Twin and machine

A twin serves machine PVs under a prefix: `<DT4ACC_PREFIX>:<machine name>`. The two sets of
PVs overlap, but they are not the same:

* the twin serves only a small part of the machine's PVs, those of the physics devices;
* it has PVs of its own, such as `<magnet>:Cm:set`, `beam:orbit:*`, `beam:twiss:*`,
  `TBT:*` and `noise:*`;
* some PVs are its own version of a machine PV. For MLS BPMs, MML has `rdX` where the twin
  has `signal:sa:X`.

Every channel therefore says where it exists: `both`, `similar` or `twin`. Users had asked
for exactly this at a workshop: mark clearly which PVs only the twin provides.

This also makes PVScope a check of how complete a twin is. In a first test, the MLS twin
answered 439 of the 584 PVs in the catalog. The missing ones were those the twin already
lists as not done yet (octupoles, skew quadrupoles, the dipole supply), MML's BPM names,
and `PAHRP:setVoltCav`.

The family table compares twin and machine only where the PV name is the same on both. The
twin's own versions are not judged: that needs a mapping, with units and signs checked
together with the facility.

## 6. Writing

**PVScope writes to the twin, never to the machine.** Every write goes through one place,
`writes.Writer`. It asks for confirmation, sends the writes in order, gives up after three
failures in a row, keeps a log, and refuses any name without the twin's prefix.

**Setpoint files hold supply setpoints only.** A twin's own magnet PVs do not reliably
follow the supply. On the MLS twin, after a supply change, `<magnet>:Cm:setCur` keeps its
old value while `Cm:rdCur` follows, and `im:I` reads 0 at full strength. Restoring such
values would overwrite the magnets with wrong ones. For the same reason these PVs can be
set, but not added to or scaled.

This has a price. If you change a magnet through `Cm:set`, comparing with a file does not
show it, and writing the supply's unchanged setpoint does not undo it. This is still open.

## 7. How the code is organised

```
sources/  ->  model.Catalog  ->  gui/
                                  ^
              live.py, live_pva.py (values)
```

| Where | What it does |
|---|---|
| `sources/` | one module per catalog source: MML AO, dt4acc device database, dt4acc `pv_list.md` |
| `facilities.py` | which source and which file each facility uses |
| `model.py` | catalog, devices and channels |
| `discovery.py`, `live_catalog.py` | find running twins, arrange what they serve |
| `live.py`, `live_pva.py` | live values over CA (aioca) and PVA (p4p) |
| `compare.py`, `setpoints.py` | the logic of comparing and of setpoint files, without Qt |
| `gui/` | windows, tables, plots, dialogs and the write queue |

Some choices that are not obvious from the code:

* **Twins are read over PVA by default.** With several twins on one computer and a unicast
  address list, a CA search reaches only one of them. The machine is read over CA.
* **aioca runs in a thread of its own**, with its own asyncio loop. Results reach the
  window as queued Qt signals.
* **The number locale is reset to `C`** once Qt has started. Qt applies the user's locale,
  and with a decimal comma the CA library cannot read `EPICS_CA_CONN_TMO=30.0`.

## 8. Still open

* **Other devices.** Vacuum, diagnostics and the rest need a source: ChannelFinder, the
  Archiver Appliance, IOC dumps, or the BESSY II PV catalog. This is a question for the
  users.
* **History.** Trends start when a channel is selected; older data needs the Archiver.
* **Following record links**, in both directions, and a view of PVs by IOC.
* **Separate CA networks** for twin and machine. There is one set of CA settings per
  process now.
* **Names and sectors.** MLS BPMs all appear in "Sector 1", because MML gives no sectors for
  them. Some KIT and ALS devices are named `family(sector,child)`, because MML has no
  better name.
* **MAX IV.** Its AO refers to Tango attributes, not EPICS PVs, so it would need a second
  way to read values.
* **Writing to the machine.** Only if it is really wanted, and then with access security,
  confirmation and a permanent record.

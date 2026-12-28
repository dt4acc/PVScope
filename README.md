# PVScope

An EPICS device and PV tool after Tango's Jive: start it, it finds the dt4acc twins running on
the network, and shows each one's devices in trees (type / family, sector, supplies, PV
names). For the selected device you see its PVs with live values, record fields, channel
info, plots, and a write box. Twin and machine can be shown side by side.

Prototype: device types (magnets, supplies, BPMs, RF, …) are recognised for the physics
devices, from MATLAB Middle Layer's accelerator object (AO) or a dt4acc device database.
Anything else a twin serves is still shown, by its name. Background and decisions:
[docs/design.md](docs/design.md).

![MLS quadrupole, live from the twin](docs/img/mls-quadrupole.png)

## Without installing: the container

To only use PVScope, nothing below has to be installed except a twin to look at. With
[Apptainer](https://apptainer.org) on Linux, from a desktop session:

```bash
apptainer pull pvscope.sif oras://registry.hzdr.de/hzb/digital-twins/accelerator/containers/pvscope:pvscope-v0-0-2.3983232
apptainer run pvscope.sif                # start window: the running twins
apptainer exec pvscope.sif pvlist        # the EPICS tools are inside too
```

No login is needed; the image is about 300 MB. It holds PVScope, its Python packages and
`pvlist`, but no facility catalogs: a twin is shown by its PV names. It uses the EPICS
settings of your shell (section 5).

Version 0.0.2 is older than this README: it does not have the family table, setpoint
files, bulk writes, the write log, `--device` or `--read-only` yet. For those, install
PVScope (section 2). Recipe and newer versions:
[pvscope container](https://codebase.helmholtz.cloud/hzb/digital-twins/accelerator/containers/pvscope).

## 1. What you need

* **Python 3.10 or later**, with a display (X11 / Wayland) for the window.
* **The Python packages** (installed in step 2): PyQt5, aioca (Channel Access), p4p
  (PV Access), numpy, matplotlib; scipy too for KIT's and ALS' catalogs (MML `.mat`
  files, the extra `[mat]`). aioca and p4p bring their own EPICS client libraries; no
  EPICS installation is needed for them.
* **`pvlist` of EPICS base** (pvAccessCPP), for finding running twins. PVScope looks
  for it on `PATH`, as `$PVSCOPE_PVLIST`, under `$EPICS_BASE/bin/$EPICS_HOST_ARCH/`,
  and in `~/cpp/epics-base/bin/linux-x86_64/`. Without it PVScope still works, but
  only with a facility given on the command line (section 4).
* **A twin to look at**: a dt4acc EPICS twin (section 3), or none, to look through a facility's
  catalog offline.
* **The facility data** the catalogs are built from (only for recognising and arranging
  devices):

  | facility | catalog from | default file |
  |---|---|---|
  | `bessyii` | dt4acc's device database + lattice BPMs + `pv_list.md` | `$DT4ACC_ROOT/src/dt4acc/custom_epics/data/standard/accelerator_setup.json` |
  | `mls` | MML AO (JSON) | `$DT4ACC_ROOT/src/dt4acc/custom_facility/mls/resources/input/ao_mls.json` |
  | `kit` | MML AO (`savemml` .mat) + the twin's magnet names | `~/Documents/dt4acc_config_data_kit/25_gev_savemml.mat`, `accelerator_setup.json` beside it |
  | `als` | MML AO (.mat) | `~/Documents/dt4acc_als_data/ao_as_loaded_from_mml.mat` |

  `DT4ACC_ROOT` defaults to `~/workspace/dt4acc` (a checkout of dt4acc). A facility whose
  files are missing is skipped when twins are recognised; its twin is then shown by
  PV names.

## 2. Install

```bash
cd pvscope
python3 -m venv .venv
source .venv/bin/activate
pip install -e .            # add [mat] for MML .mat catalogs (KIT, ALS): pip install -e ".[mat]"
```

This gives the command `pvscope`. Without installing, from the checkout:
`PYTHONPATH=src python3 -m pvscope`.

## 3. Start a twin

In a shell of its own, from a dt4acc checkout with dt4acc installed (see dt4acc's
README). Give every twin its **own prefix**: two twins with the same prefix serve the
same PV names (`<prefix>:beam:orbit:x`, `<prefix>:TBT:...`) and clients get one or the
other.

```bash
DT4ACC_PREFIX=BTWIN python -m dt4acc.custom_facility.bessyii.run_bessyii_twin   # BESSY II ring
DT4ACC_PREFIX=MTWIN python -m dt4acc.custom_facility.mls.run_mls_twin           # MLS
DT4ACC_PREFIX=KTWIN python -m dt4acc.custom_facility.kit.run_kit_twin           # KIT (needs its data, see dt4acc)
```

A twin ends with an interactive Python console; it stops when that console gets end of
input. To run one in the background, keep its input open:
`... run_bessyii_twin < <(sleep infinity) &`.

## 4. Start PVScope

```bash
pvscope
```

The **start window** lists what runs on the network, as Jive's server tree does: it
searches for PV Access servers, lists their PVs, groups them by prefix and recognises
each twin's facility.

| Prefix | Facility (recognised) | PVs | names known | Servers | Host |
|---|---|---|---|---|---|
| BTWIN | bessyii | 3012 | 2242 | soft IOC (3010) + p4p (2) | … |
| KTWIN | kit | 897 | 184 | soft IOC (895) + p4p (2) | … |

* **Open twin** (or double click a row) opens a device window for that twin, reading
  it over PV Access. Several twins can be open at once, one window each.
* **Search again** after starting or stopping a twin.
* **Open catalog offline** opens a facility's catalog without a twin: for designing and
  planning, or to read the machine.
* A twin's window shows **what the twin serves**, nothing else. The facility catalog only
  arranges it (type, family, sector, supply); what it does not know goes under the
  device the name starts with, or under *other*. The **Names** tab shows every PV as a
  tree of its name parts.
* A row marked with *PVs served twice* means two twins share a prefix.

Without the start window, name the facility and the twin's prefix:

```bash
pvscope bessyii --twin-prefix BTWIN             # BESSY II catalog, twin BTWIN
pvscope mls --twin-prefix MTWIN --machine       # also read the machine's PVs (read only)
pvscope kit --twin-prefix KTWIN --protocol ca   # read the twin over CA instead of PVA
pvscope als                                     # catalog only, no twin
pvscope mls --twin-prefix MTWIN --device Q1M2K1RP  # start at a device or supply
pvscope mls --twin-prefix MTWIN --read-only     # no writes, not to the twin either
pvscope kit --list                              # print the catalog, no window
pvscope kit --source /path/to/other_savemml.mat # another catalog file
```

`--twin-prefix` defaults to `$DT4ACC_PREFIX`. The prefix and *via CA / PVA* can also be
changed in the window.

## 5. Network settings

PVScope uses the usual EPICS client settings of the shell it is started from
(`EPICS_CA_ADDR_LIST`, `EPICS_CA_AUTO_ADDR_LIST`, `EPICS_PVA_ADDR_LIST`, …); the twins
must be reachable with them. On the same subnet the defaults (broadcast) are enough.

* **Twins are read over PV Access.** With several twins on one computer and a unicast
  address list (e.g. `EPICS_CA_ADDR_LIST=127.0.0.1`), a CA search reaches only the twin
  started last; PVA reaches all of them.
* **The machine is read over CA**, with the same settings: tick *machine* only where the
  machine's IOCs (or a gateway) are reachable.
* **Writes go to the twin only**, after a confirmation. Writing to the machine is
  disabled.

To try it on one computer without anything leaving it, start the twins *and*
PVScope in shells with:

```bash
export EPICS_CA_ADDR_LIST=127.0.0.1 EPICS_CA_AUTO_ADDR_LIST=NO
export EPICS_CA_SERVER_PORT=5094 EPICS_CAS_SERVER_PORT=5094 EPICS_CA_REPEATER_PORT=5097
export EPICS_CAS_INTF_ADDR_LIST=127.0.0.1 EPICS_CAS_BEACON_ADDR_LIST=127.0.0.1 EPICS_CAS_AUTO_BEACON_ADDR_LIST=NO
export EPICS_PVA_ADDR_LIST=127.0.0.1 EPICS_PVA_AUTO_ADDR_LIST=NO EPICS_PVAS_INTF_ADDR_LIST=127.0.0.1
export EPICS_PVA_SERVER_PORT=5095 EPICS_PVAS_SERVER_PORT=5095 EPICS_PVA_BROADCAST_PORT=5096 EPICS_PVAS_BROADCAST_PORT=5096
```

## 6. What you see in a twin's window

* **Trees**: *Type / family* (quadrupoles → Q1 → Q1-S1-01), *Sector*, *Supplies* (supply →
  the magnets it drives), *Names* (every PV by its name parts). The search box filters
  them all, on device, family, supply and PV names.
* **Supplies and magnets are linked**, as Jive links devices: a magnet shows its supply's
  setpoint and readback first (green) and names its supply and the supply's other magnets
  as links; a supply lists its magnets. Following a link selects it in its tree; back /
  forward (Alt+Left / Alt+Right) walk the history. Double click a magnet's supply row to
  go to the supply.
* **Channels**: role, the PV as named on the machine, live value in the twin (and on the
  machine), units, where the PV exists (*machine + twin*, *twin's version*, *twin only*),
  protocol, alarm.
* **Family table**: click a type, a family, a sector or a type of supplies in a tree to see
  all its devices as rows, with setpoint and readback (BPMs: x and y); *Columns* chooses
  other channels. Click a header to sort, double click a row to go to the device (or, in
  the supply column, to the supply).
* **Twin against machine**: with *machine* ticked, the table adds the machine's values and
  Δ = twin − machine, and marks a Δ beyond the tolerance: |Δ| > absolute + relative ×
  |machine| (1 % and 0 at first). Give an absolute part, in the column's units, for values
  near zero (steerers, orbit). Sorting by Δ sorts by its size. PVs that are the *twin's
  version* show Δ in grey and are never marked: their units or meaning may differ.
* **Record fields** (`DESC`, `RTYP`, `EGU`, `SCAN`, limits, links, …), **channel info**
  (server, access rights, type, limits), **value / structure** (an NTTable as a table) of
  the selected channel.
* **Plot**, after Jive's attribute charts: a number as a live trend, an array as a curve
  (turn by turn over turns, optics over lattice elements), an image as an image (pinhole
  cameras), an NTTable column by column. Zoom, pan, save; *open in window* (or double
  click a row) keeps a plot in its own window while you look at other devices.
* **Write** to the twin, with a confirmation; a supply driving several magnets says so.
* **Change many devices**: select rows in a family table, *Write …*: set a channel they all
  have, or add to / multiply its present value. The confirmation lists old and new for each
  PV; a shared supply is written once and says how many of its magnets were not selected.
* **Setpoints** (top right): save those shown or the whole twin's to a file, compare the
  twin with a file later, restore the differences (to the twin only). Files hold the supply
  setpoints, not the twin's own magnet PVs (`Cm:set`, `im:I`): a magnet changed through
  those is neither saved nor restored.
* **Write log** (in the same menu): every write of this window with time, old, new and
  result. It is lost when the window closes unless saved as CSV.
* **Right click** a row: copy the twin's or the machine's PV name, go to the supply, plot.
* **Search** with `*` and `?` to match a whole name, e.g. `Q1*K1*`; earlier searches are
  offered while typing (Enter keeps one).

## 7. When something does not work

| what | why, what to do |
|---|---|
| start window: *0 PVA servers* | no twin running, or not reachable with the shell's EPICS settings (section 5); *Search again* after starting one |
| start window: *search failed: pvlist … not found* | install EPICS base or point `PVSCOPE_PVLIST` at its `pvlist`; or start with a facility (section 4) |
| a twin's row: *facility not recognised* | its facility's files are missing (section 1) or it is a new facility: the window still shows all its PVs by name |
| values stay *…* then *not found* | the PV is not reachable: wrong prefix, the twin stopped, or CA with several twins on one computer (use *via PVA*) |
| a twin stops right after starting | its console got end of input: keep stdin open (section 3) |
| `Unable to find a real number in EPICS_CA_CONN_TMO` | a decimal comma locale; PVScope resets the number locale, use `pvscope` rather than importing the window yourself |

## Tests

```bash
python -m pytest
```

## License

GNU General Public License v3 (GPLv3), as dt4acc; see [LICENSE](LICENSE).

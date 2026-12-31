# tipd

A USB-C and USB Power Delivery analyzer for Linux, using TI's **TI-PD-ANALYZER** ("Titan", USB ID `0451:ace9`).
Put the analyzer between any two USB-C devices and see what they say to each other, what the wire really carries,
and what is wrong.

![The graphical interface showing a dock negotiating DisplayPort](docs/screenshot.png)

*The simulated `dock` capture, which you can open yourself without any hardware.*

- **Decodes** PD 2.0 to 3.2: power contracts, PPS, AVS and EPR, swaps, cable e-markers, Discover Identity,
  DisplayPort, Thunderbolt and USB4 entry, extended and chunked messages, down to single bit fields.
- **Measures** VBUS voltage, current, power and energy, and both CC lines, about 50 times per second.
- **Diagnoses**: hard and soft resets, missing GoodCRC, bad CRC, protocol timeouts, refused requests, capability
  mismatch, voltage out of range, too much current for the contract or the cable, lost HPD and more.
- **Compares** the wire with what the device under test believes, over ssh with nothing to install there: Type-C and
  PD state, DisplayPort lanes, rate and pin assignment, MST time slots, USB devices.
- **Passive.** It only listens. The analyzer's active modes and firmware update are deliberately not implemented.

It needs Python 3.11 or newer and `libusb-1.0`, nothing else, so it also runs on small ARM boards.

## Install

```sh
sudo apt install libusb-1.0-0 pipx
pipx install git+https://github.com/Hrastovc/TI-PD-ANALYZER-LINUX
tipd doctor        # checks everything and prints the udev rule if access is missing
```

To run it from a checkout without installing: `PYTHONPATH=src python3 -m tipd`.

## Connect

Plug the analyzer's own USB port into the computer that runs `tipd`, and put its USB-C plug and receptacle in line
between the two devices.

**Start capturing first, then plug in.** Capabilities, the contract, the cable's identity and alternate modes are
exchanged only in the first second after a connection is made. On a link that is already up, `tipd` still measures and
shows new messages, and says that the negotiation was missed.

## Use

| Task | Command |
|---|---|
| Graphical interface | `tipd web` |
| The same, with a device under test | `tipd web --dut root@device` |
| Watch traffic in the terminal | `tipd live` |
| Record it as well | `tipd live -o run.pda` |
| Catch a rare fault, then stop | `tipd live -o fault.pda --until "hard reset" --after 5` |
| Diagnose the connection now | `tipd report --dut root@device` |
| Diagnose a recording | `tipd report run.pda` |
| Shareable report | `tipd report run.pda -f html -o report.html` |
| Every field of every message | `tipd show run.pda -a -v` |
| Volt, ampere and watt meter | `tipd meter`, or `tipd meter --csv` |
| What a Linux device knows about its USB-C | `tipd host root@device` |
| For scripts | `tipd export run.pda -f jsonl`, `-f csv` |
| Try it without hardware | `tipd sim dock -o demo.pda && tipd web demo.pda` |

`tipd live --until` exits with status 3 when nothing matched, and `tipd report --check` with status 1 when there are
errors, so both work in test scripts. Captures are TI's own `.pda` format.

### Inspecting the device under test

`--dut` and `tipd host` run one read-only shell script over ssh. Reading DisplayPort link and MST state needs root
there. Two side effects are worth knowing:

- Reading the MST state makes the graphics driver talk to the dock, and docks may answer with a burst of DisplayPort
  Attention messages (`IRQ_HPD`). They show up in a running capture.
- `tipd host --tcpm-log` includes the kernel's port manager log. On many kernels **reading that log empties it**, which
  is why it is never read unless asked for.

### Reading the numbers

- VBUS has a resolution of 89 mV and no per-unit calibration. It tells 9 V from 5 V, not 5.00 V from 5.05 V.
- The sign of the current is its direction through the analyzer. Swapping the two sides flips it.
- Times come from the analyzer's clock. On the unit used for development it runs 0.8 % slow; `tipd doctor` measures yours.
- A PD analyzer sees the CC and VBUS wires. A negotiated DisplayPort or USB4 mode does not prove that the high-speed
  link trained; `--dut` answers that from the other side.

## Remote use

`tipd web` serves only to the local computer. For an analyzer on another machine, forward the port:
`ssh -L 8451:localhost:8451 host tipd web --no-browser`. With `--listen ADDR` it is reachable from the network,
protected by a token in the printed address but not encrypted.

## Development

```sh
python3 -m pytest        # needs no hardware
uvx ruff check src tests
```

| Path | Content |
|---|---|
| `src/tipd/libusb.py`, `device.py` | USB access, registers, the capture loop |
| `src/tipd/titan.py`, `pda.py` | the analyzer's record format and capture files |
| `src/tipd/pd/` | PD message decoding, free of I/O |
| `src/tipd/session.py` | connection state and diagnosis |
| `src/tipd/host.py` | snapshot of the device under test |
| `src/tipd/web/` | graphical interface |
| `docs/analyzer.md` | how the analyzer works, including what was measured on hardware |
| `research/ti_interface/` | the interface notes this project started from |

## License

GPL-3.0. Not affiliated with Texas Instruments. TI's installer and firmware are not part of this repository.

---
name: cfs-hardware-debug
description: Use when debugging or extending the CFS on the real printer (Creality K1 Max) — SSH and Moonraker connectivity, where Klipper/Moonraker/box logs live and how to collect them into dumps/, setting up the RS485 capture proxy between Klipper and the tty device, decoding captures, and reverse engineering the closed Cython *.so modules with radare2. Also sets the mandatory rule that every hardware-facing function an agent implements is validated against a dump.
---

# Debugging the CFS hardware

## Mandatory rule: no function without a dump

Every function an agent implements against the hardware (a driver command, a protocol field, a
macro step that sends frames) needs a validation stage before it can be called done:

1. **Get a dump:**
   - **Preferred:** a capture through the proxy (below), with a `mark` before each step. The proxy
     sees the wire independently of the driver, so it is the reference for new driver behaviour.
   - **Also accepted:** the driver's own `debug_dump` (`CFS_DEBUG_DUMP ENABLE=1`, `CFS_DUMP_MARK
     TEXT=`; same format, files `logs/cfs_dump_<date>_<HH>.txt[.gz]`). It needs no Klipper restart.
     It was validated byte for byte against the proxy (`dumps/capture-2026-12-10-debug-dump-validation/`).
     It cannot catch a bug in the driver's own serial layer.
   - **Otherwise:** a dump from a gcode command that already exists (`CFS_QUERY FN= DATA_HEX=`,
     `CFS_FILAMENT_STATUS`, `CFS_STATUS`, the lines it writes to `klippy.log`).
2. Store it in `dumps/<date>-<topic>/` with a README. Label each fact `[log]` or `[inf]`.
3. Write a replay test from the dumped bytes (`tests/capture_replay.py`, `CaptureSerial`, or
   `FakeSerial` in `tests/test_bus.py`).

A function without a dump is marked **unverified** in its code comment and in the docs. It is not
used in a macro that moves filament or the head.

## Connectivity

- Host `root@drukarka.localdomain`, dropbear SSH. The password is never stored in the repo or in a
  file. Pass it per command:

  ```sh
  # PRINTER_PW is set in the interactive shell only (never in a file or a commit).
  P(){ SSHPASS="$PRINTER_PW" sshpass -e ssh -o StrictHostKeyChecking=no \
       -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR -o ConnectTimeout=8 root@drukarka.localdomain "$@"; }
  ```

  `sshpass` is in the nix profile. Key auth and host keys are unreliable on this dropbear setup.
  It sometimes refuses one login with "Permission denied"; retry once.
- **BusyBox:**
  - `scp -O` (there is no sftp-server);
  - no `pkill`, so use `ps | grep <name>` and `kill <pid>`;
  - no `sort -h`;
  - `/tmp` is tmpfs (lost on reboot).
- **Moonraker** on port 7125:
  - `POST /printer/gcode/script {"script": "..."}` runs gcode;
  - `GET /printer/objects/query?creality_cfs&extruder=target` reads state;
  - a macro error comes back as an HTTP 400 traceback; read the real message in `klippy.log`;
  - stop the command chain when a call fails.
- **Services:**
  - Klipper: `/etc/init.d/S55klipper_service start|stop|restart`;
  - Moonraker: `S56moonraker_service`. If a restart leaves it stopped, remove
    `/var/run/moonraker.pid` and start it.
- **RS485 adapter:**
  - `/dev/serial/by-id/usb-1a86_USB_Serial-if00-port0` at 230400 baud;
  - it can drop with `EIO` (the proxy dies), and comes back after a reboot.
- **Box address:** after a CFS power loss the box answers only the A1 broadcast `f7fe0500a1fefef8`.
  The driver re-addresses it on the next missed heartbeat (A1, then A0 with the UID from the reply;
  `auto_address`). Check `printer.creality_cfs.readdress_count` and the `cfs: box was unaddressed`
  line in `klippy.log`. By hand: `CFS_ADDRESS`. With an older driver: send the stock A0 frame
  `f7fe1000a0015c5130031491b0154c303933c1` (this box's UID) with `CFS_SEND_HEX`.

## Where things are on the printer

| What | Path |
|---|---|
| Klipper log (daily rotation `klippy.log.YYYY-MM-DD`) | `/usr/data/printer_data/logs/klippy.log` |
| Moonraker log | `/usr/data/printer_data/logs/moonraker.log` |
| Other logs | `/tmp/mcu_update.log`, `/tmp/*.log` (tmpfs) |
| Configs and backups (`backup-*` dirs) | `/usr/data/printer_data/config/` |
| Klipper source and extras | `/usr/share/klipper/klippy/`, `/usr/share/klipper/klippy/extras/` |
| Closed Cython modules | `/usr/share/klipper/klippy/extras/*.cpython-38-mipsel-linux-gnu.so` (`box_wrapper`, `serial_485_wrapper`, `filament_rack_wrapper`, `prtouch_v1..3_wrapper`) |
| Box data (materials, RFID, slot map) | `/usr/data/creality/userdata/box/*.json` |
| Box firmware | `/usr/share/klipper/fw/cfs/` |
| Klipper Python env | `/usr/share/klippy-env/bin/python` (3.8.2), packages in `tools/target/k1max-klippy-env.txt` |
| Capture work directory (persistent) | `/usr/data/cfs-capture/` |

## Collecting logs

1. Cut a time window on the printer; the full log is large:

   ```sh
   grep -E '^\[(INFO|WARNING|ERROR)\] 2026-12-10 0[0-2]:' klippy.log > /tmp/kw.log
   ```
2. Copy with `scp -O` and compare `md5sum` on the printer with `md5 -r` locally.
3. Filter before committing: drop `objects/query`, `_handle_query`, `statistics_ext`,
   `serialhdl:handle_default` and `reactor:_check_timers`, and keep gcode, `cfs` and
   WARNING/ERROR lines. Cut lines to 500 chars.
4. Store as `dumps/<folder>/klippy_window.log` (`.gitignore` keeps `*.log` under `dumps/`).
   Delete the copies on the printer once the md5 sums match.

## Proxy between Klipper and the tty

`tools/cfs_serial_proxy.py` (stdlib, runs on the printer) opens the real adapter, creates a pty for
Klipper, and logs every chunk with a timestamp.

1. Copy it: `scp -O tools/cfs_serial_proxy.py root@...:/usr/data/cfs-capture/`.
2. Stop Klipper: `/etc/init.d/S55klipper_service stop`.
3. Start the proxy. Use the persistent dir, not `/tmp`:

   ```sh
   cd /usr/data/cfs-capture && nohup python3 cfs_serial_proxy.py run \
     --real /dev/serial/by-id/usb-1a86_USB_Serial-if00-port0 --virt /tmp/cfs_virt \
     --out /usr/data/cfs-capture/cap_<name> > proxy.log 2>&1 &
   ```
4. In the printer's `creality_cfs.cfg`: `serial: /tmp/cfs_virt`. Start Klipper and check for
   `Printer is ready`.
5. Before each step, add a marker:
   `python3 cfs_serial_proxy.py mark "<step>" --out /usr/data/cfs-capture/cap_<name>`.
   **The `--out` must be the running capture.** On 2026-12-10 the markers went to a stale file and
   had to be merged back by time.
6. When done:
   - marker `TEST DONE`;
   - stop Klipper;
   - `kill <proxy pid>`;
   - copy the `.txt` / `.bin`, check the md5 sums;
   - set `serial:` back to the by-id path;
   - start Klipper;
   - delete the capture from the printer.
7. Decode on the host: `python3 tools/decode_capture.py --marks cap_<name>.txt > frames_decoded.txt`.
   Every frame should be `ok`; `junk` lines are bytes that do not form a frame.

## Closed Cython `.so` modules (radare2)

The factory logic (`box_wrapper`, `serial_485_wrapper`) is compiled Cython for mipsel and stripped.

- Copy the files to a local reverse-engineering directory **outside the repo**. Never commit them
  (vendor code; `*.so` is in `.gitignore`).
- `radare2`, `r2` and `rabin2` are in the nix profile.

```sh
rabin2 -I box_wrapper.cpython-38-mipsel-linux-gnu.so   # arch mips, 32-bit, little endian
rabin2 -E box_wrapper...so | grep PyInit               # module entry point
rabin2 -i box_wrapper...so                             # imports: Python C API (PyObject_Call, ...)
rabin2 -zz box_wrapper...so > strings.txt              # all strings
```

- **Names come from the strings.** Cython keeps:
  - method and argument names (`__pyx_n_s_*` interned strings);
  - Python-level string constants (`__pyx_k_*`);
  - docstrings and log formats (`"cut sensor state:%d"`, `box_extrude_material`, ...).

  Group them by the class prefix (`BoxAction.`, `MultiColorMeterialBoxWrapper.`) to rebuild the
  class and method list.
- **Functions:** `r2 -A <so>`, then:
  - `afl` lists functions (automatic analysis misses many bodies);
  - `axt @ <string addr>` finds the code that uses a string;
  - `pd 200 @ <addr>` disassembles around it.

  Rebuild the `PyMethodDef` tables (name pointer, function pointer, flags, doc) in `.data` to map
  method names to code addresses.
- **mipsel calls** go through `jalr $t9`, with targets loaded `gp`-relative from the GOT. Map each
  GOT slot to the import table to see which C API a call reaches.
- **Cross-check with logs:** the module logs its stages (`OOObox extrude_material_part stage5`,
  `state: EXTRUDE_ERR8[0xc]`). A capture plus `klippy.log` often answers faster than the
  disassembly (see `docs/extrude-err8.md`).
- Record results in `docs/reverse-engineering.md`, labelled `[str]` (string table), `[log]`, `[cfg]`
  or `[inf]`, and say what is still unresolved.

# RS485 captures between the printer and the CFS

One folder per session. Each folder has a README with what was done, the files and the findings.
Every fact is labelled [log] (seen in the capture or the Klipper log) or [inf] (inferred).

| Folder | Session |
|---|---|
| `capture-2026-12-08-spool1-extrude3x/` | Stock firmware: slot 1 feed three times |
| `capture-2026-12-08-cube-orca-t-sequence/` | Stock firmware: OrcaSlicer print with T0–T3 tool changes; slot 2 feed failure |
| `capture-2026-12-10-night-rewind-readdress/` | This driver: slot 1 rewind failure, CFS power reset, box loses its address |
| `capture-2026-12-10-feed-spools-2-4/` | This driver: feed to the extruder sensor and rewind, slots 2, 3 and 4 |
| `capture-2026-12-10-cut-purge-change-2-3-4/` | This driver: cut with filament, purge at the chute, tool changes 2 → 3 → 4, one EXTRUDE_ERR8 |
| `filament_change_log_single_cfs.txt` | Older stock-firmware Klipper log of a filament change |

## How to capture

Use `tools/cfs_serial_proxy.py` (stdlib only, runs on the printer's Python 3.8). It opens the real
adapter, makes a pty for Klipper, and writes two files:
- `<out>.txt`: one line per chunk, `date time epoch dir hex` (`<` host to box, `>` box to host),
  and `MARK` lines;
- `<out>.bin`: the raw bytes.

Setup steps: README.md, "Capturing RS485 traffic". In short:

1. Stop Klipper.
2. Start the proxy with `--real <by-id path> --virt /tmp/cfs_virt --out /usr/data/cfs-capture/<name>`.
3. Set `serial: /tmp/cfs_virt` in `creality_cfs.cfg`.
4. Start Klipper.
5. Add a marker before each step: `cfs_serial_proxy.py mark "<text>" --out <same out>`.

For prints, `tools/add_cfs_markers.py` adds `M118 CFS_MARK` lines to a G-code file. Klipper does
not log `M118` from a print file, so use the `klippy.log` lines to find the tool changes.

Do not change the proxy's output format without updating this README and the decoder.

## How to decode

```sh
python3 tools/decode_capture.py --marks <name>.txt > frames_decoded.txt
```

Output columns: `time dir addr status fn data crc raw`, plus `float=` for 4-byte `0x10` and `0x0E`
replies. The decoder joins the chunks and splits frames with the same rules as the driver
(`split_frames`). Bytes that do not form a frame are printed as `junk`.

## Klipper log windows

`klippy_window.log` in each folder is the matching `klippy.log` time range. In the 2026-12-10
folders it is filtered to gcode, `cfs` and warning/error lines (status queries, stats and config
dumps removed) to keep the size down.

## Cleaning the printer

The captures are deleted from the printer once they are copied here and their md5 matches.

# Factory cut: what the K1 Max does (evidence and open points)

Status: findings from the stock `box_wrapper` module, the printer config and the Cube capture
(`dumps/capture-2026-12-08-cube-orca-t-sequence/klippy_window.log`). Nothing here has been
tested on a probe run yet.

Evidence labels: **[log]** seen in klippy log, **[cfg]** printer config, **[str]** string table
in `box_wrapper.cpython-38-mipsel-linux-gnu.so`, **[inf]** inference, not yet confirmed.

## 1. The cut sensor

- **[cfg]** `config/box.cfg:44`: `switch_pin: nozzle_mcu:PA8` (no `^`/`!` modifiers). This is the
  endstop on the hotend board that you mentioned. The line `# switch_pin:!nozzle_mcu:PB9` is an
  older commented value.
- **[log]** Each cut produces `CUT SENSOR STATE: 1` (closed) and later `CUT SENSOR STATE: 0`
  (open), handled by Klipper's `buttons` module. The factory code handles both edges.
- **[str]** Error strings: `cut error, cut sensor not detected, cutting not rebound` (key841),
  `cut position error` (key855), `no cutter` (key856), `the presence of filament when cutting
  detected` (key854), `Cut sensor not triggered.`, `[box] cut sensor not detected`.

Polarity: the factory config has no inversion, so the log state 1 means a closed contact.
- **[user, 2026-12-09]** `QUERY_BUTTON BUTTON=cfs_cut` reports `RELEASED` at rest (normal state,
  no cut needed) and `PRESSED` when the cutter hits the bumper or the switch is pressed by hand.
  This matches `CFS_STATE.cut_pressed` = 0 at rest.
A config copy must use the same pin and polarity, and the probe below checks the rest state
(expected 0) before any move.

## 2. Factory sequence (from the log)

Cube print, first tool change in the capture (`T1A -> T1D` path, then cut):

| Time | Event |
|---|---|
| 21:33:27.253 | `close_model_fan()` |
| 21:33:27.258 | `z_down` (`move_z: 0.8`) |
| 21:33:27.695 | `box_action.move_to_cut` starts |
| 21:33:33.69 | `CUT SENSOR STATE: 1` (about 6 s after the start) |
| 21:33:34.8 | `Cut sensor triggered.` and `move_to_cut() = True` |
| 21:34:01.0 | `CUT SENSOR STATE: 0` (about 26 s after the trigger) |

The same pattern repeats for the other cuts in the capture: trigger 2.2 s after the start, and
release 26 to 34 s after the trigger (21:36:49, 21:59:16, 22:01:33, 22:03:42).

`cut_run_count: 1` in `box.cfg` means the factory cuts once per change.

## 3. Positions and speeds (`box.cfg`, first value of each `a#b#c` list)

| Key | Value | Note |
|---|---|---|
| `pre_cut_pos_x` / `pre_cut_pos_y` | 38 / 230.0 | approach point |
| `cut_pos_x` / `cut_pos_y` | 38 / 306.0 | nominal cut point. The factory searches for the real one. |
| `cut_pos_offset` | 1.3 | **[inf]** offset from the sensor trigger. Sign and use not confirmed. |
| `cut_velocity` | 7000 mm/min | 117 mm/s |
| `extrude_pos_y` | 307.5 | spool-change park, close to the cutter |

## 4. The factory searches for the cut position

- **[str]** `cut_hall_find_zero`, `cut_hall_find_test`, `cut_hall_zero`, `cut_hall_test`,
  `cut_find_start_offset_y`, `Found cut position y:`, `MODIFY_BOX_CFG CUT_POS_Y=`,
  `BOX_FIND_CUT_POS`, `MOVE_BOX_PRE_CUT_POS`, `MOVE_BOX_CUT_POS`.
- **[inf]** This is a stepped search in Y from the pre-cut point until the sensor closes. The
  found Y is stored (`MODIFY_BOX_CFG CUT_POS_Y=`). This fits "small chunks until the endstop
  catches it".

## 5. Open points

1. **Which motion closes the sensor.** The trigger comes about 6 s after the start, which is
   longer than the last 76 mm at 117 mm/s (about 0.65 s). Either the head travels a long way
   before the blade contact, or the contact happens during a search. A probe run will show it.
2. **Is there a cutter motor.** `fan0` and `fan2` `SET_PIN` calls exist in the module, but none
   appear around a cut in the capture. **[inf]** They are the box fans (`LOAD_MATERIAL_CLOSE_FAN2`
   and the model fan), not the cutter. Not confirmed.
3. **Stroke length and direction** (`cut_pos_offset` sign and value).
4. **Filament check before cutting.** The factory refuses to cut if filament is present
   (key854). Which sensor it uses is not confirmed (`filament_sensor_2` in `box.cfg`, or the
   CFS-side sensors).
5. **Single-material prints.** The filament may run straight to the extruder without a
   change, so no cut is needed. Leave that case for later (see `docs/fixture-plan.md` 9.2).

## 6. Probe plan (small chunks, as agreed)

The macro draft in `config/cfs_macros.cfg` does this:

1. Confirm the switch is open (rest state 0). Stop if it is already closed.
2. Move from the current Y toward `MAX_Y` in `STEP` mm chunks (default 0.5 mm), each chunk
   followed by `M400`.
3. Stop when `CFS_STATE.cut_pressed` turns 1, and store `cut_trigger_y`. Stop with an error at
   `MAX_Y` if it never closes.
4. Compare `cut_trigger_y` with `cut_pos_y` (306.0). Record the value in this file.

Run it only with the toolhead clear of the blade, no filament in the path, and the printer
watched. Nothing here moves the head to a cut stroke yet. `CFS_CUT_FILAMENT` raises an error
until the stroke is verified.

## 7. First probe run (2026-12-09, Klipper log)

- Probe start: pre-cut point (38.00, 230.00), step 0.50 mm, max Y 310.00. XY was homed first.
- Result: `CFS cut probe: sensor closed at Y=305.50 (within one step)` at 00:24:55.
  Factory `cut_pos_y` is 306.0, so the contact is 0.5 mm short of it.
- At the time of the query the switch was still PRESSED and the head was at (38.00, 305.50, 6.19).
  The probe does not back off, so the head stays on the blade until someone moves it.
- Earlier probe calls (00:23:26, 00:23:46, 00:24:17, 00:24:20, 00:24:41) logged only the start line,
  and only the 00:24:41 run reached the sensor. The cause is not known yet.
- `CFS_CUT_FILAMENT` was called three times (00:23:38, 00:23:52, 00:24:31). The user sent them by
  hand to test the guard. Each call was refused, as designed.

## 8. Each cut checks the switch (2026-12-15)

- [log] 2026-12-15 01:34:03: the first `T2` of a print had to change from spool 2 (loaded from
  before) to spool 3. `CFS_CUT_FILAMENT` refused, "cutter check not passed this boot": the start
  G-code ran `T` before `CFS_CHECK_CUTTER`.
- [log] 01:34:15: `CFS_CHECK_CUTTER` by hand passed with spool 2 loaded. [inf] Its stroke cut the
  filament. The change after it cut, retracted 20 mm and rewound spool 2, and `filament_sensor_2`
  still saw filament, so the spool 3 load was refused (01:35:30). A later feed of spool 3 ended
  with `EXTRUDE_ERR8` after about 1013 mm (01:36:37). [inf] The cut stub stayed in the toolhead.
- Since then every `CFS_CUT_FILAMENT` stroke reads `cfs_cut` at CUT (after `G4` and `M400`) and
  fails, with the head back at PRECUT, when it was not pressed. A pressed stroke sets
  `cut_verified`. A change no longer needs `CFS_CHECK_CUTTER` first.
- `CFS_CHECK_CUTTER` refuses while `filament_sensor_2` sees filament (from the console), or skips with
  a message (in a print), unless `FORCE=1`.


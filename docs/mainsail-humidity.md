# Box humidity in Mainsail: temporary `sht3x` alias

**Status: workaround, 2026-12-12.** Remove it once Mainsail finds the humidity object by
`sensor_type` (issue drafted below; not yet filed).

## Why

Mainsail's temperature panel shows extra values (humidity, pressure, ...) under a
`temperature_sensor <name>` row only when Klipper has a companion object `<type> <name>` whose type
is on a fixed list in its source (`src/store/variables.ts`: `aht10`, `aht1x`, `aht2x`, `aht3x`,
`bme280`, `htu21d`, `sgp40`, `sht3x`, `sht4x`, `temperature_combined`).
`TemperaturePanelListItem.vue` then lists every key of that object except `temperature`. A custom
`sensor_type` such as `creality_cfs` is never looked up.

## What the driver does

For each `[temperature_sensor <name>]` with `sensor_type: creality_cfs`, the driver also registers
the object **`sht3x <name>`**, for example `sht3x cfs_box`. Its status is
`{"temperature": <box °C>, "humidity": <box %RH>}` from fn `0x0A` (None before the first reading).

- **It is a display alias, not a real SHT3x sensor.** Klipper and Moonraker do not use it. Macros
  should read `printer.creality_cfs.box_humidity`, not this object.
- Option in the `[temperature_sensor]` section: `humidity_object: sht3x` (default). Another listed
  type (for example `aht10`) works too; an empty value turns the alias off.
- A real `[temperature_sensor <same name>]` with `sensor_type: SHT3X` cannot exist next to it (same
  section name), so the name cannot clash.
- Fluidd was not checked.

## Removing it

When Mainsail supports the lookup below: set `humidity_object: creality_cfs` in
`config/creality_cfs.cfg` (the object becomes `creality_cfs cfs_box`, no code change), check
Mainsail, then make that the driver default and drop this workaround text.

## Issue draft for mainsail-crew/mainsail (feature request form)

Searched first: no open issue. #2491 ("Support for graphing additional ADC sensors", closed not
planned) asked for charting, which needs Moonraker history; this request does not.

**Title:** Show humidity (and other extra values) for temperature sensors whose type isn't in
`additionalSensors`

**Requested feature:** The temperature panel already shows humidity, pressure, and so on under a
`temperature_sensor <name>` row when Klipper has a companion object `<type> <name>`. The type has
to be in the hard-coded `additionalSensors` list in `src/store/variables.ts`. Please also look up
the companion object from the sensor's configured `sensor_type`: read
`printer.configfile.settings["temperature_sensor <name>"].sensor_type`, lowercase it, and if
`printer["<sensor_type> <name>"]` exists, show its extra keys the same way. The built-in sensors
already follow this naming (`sensor_type: BME280` registers `bme280 <name>`), so the current list
keeps working, and any Klipper extra module with a combined temperature and humidity sensor works
without a Mainsail change for each new type.

**Solves the following problem:** A Klipper extra module can register its own sensor type with
`heaters.add_sensor_factory()` and expose humidity in an object named after that type. Here: an
RS485 filament dryer box that reports box temperature and humidity
(`[temperature_sensor cfs_box]`, `sensor_type: creality_cfs`). The temperature is shown and
charted; the humidity is not, because `creality_cfs` is not on the list. The only workaround today
is a fake object under a listed type (`sht3x cfs_box`), which is misleading and depends on that
list staying unchanged.

**Additional information:** Only the current value next to the temperature is needed, no charting
or history (so not blocked like #2491). Alternatives: check the `temperature_sensor` object's own
status for extra keys, or a user setting with extra companion object types.

# Ariston Nimbus Integration for Home Assistant

Custom integration for [Ariston NET remotethermo](https://www.ariston-net.remotethermo.com). It polls the cloud API and exposes your plant as Home Assistant entities (climate, DHW, sensors, and heat-pump energy statistics).

The integration is developed primarily for **Ariston Nimbus** heat pumps. Other Ariston models that appear in the same portal may work for climate and DHW, but heat-pump histogram energy is only fetched for plants that support the Nimbus metering API.

**Requirements:** Home Assistant **2026.11** or newer (climate/water heater native temperature API). The **Recorder** integration must be enabled.

## Installation

### HACS (recommended)

1. Add this repository as a [custom HACS repository](https://hacs.xyz/docs/faq/custom_repositories/).
2. Install **Ariston Nimbus Integration**.
3. Restart Home Assistant.

### Manual

Copy `custom_components/ariston` into your Home Assistant `config` folder, then restart.

## Setup

1. Go to **Settings → Devices & services → Add integration**.
2. Search for **Ariston Nimbus Integration**.
3. Enter your remotethermo **email** and **password**, optional **name**, and optional **gateway** ID (see below).
4. Finish the wizard. Entities are created automatically for whatever your plant reports.

Use **Configure** on the integration card for polling intervals, zone count, logging, and heat-pump slot mode.

### Multiple plants on one account

If more than one appliance is linked to your account, each has its own gateway ID in the remotethermo URL when you select it under **Manage appliances**. Add **one config entry per plant**, using a unique name and the matching **Gateway** value.

### Options

| Option | Default | Description |
|--------|---------|-------------|
| **Get period** | 30 s | Minimum interval between API read cycles (30–3600). |
| **Set period** | 30 s | Delay before sending queued parameter changes (30–3600). |
| **Max set retries** | 5 | Retries when a write fails (1–10). |
| **Logging** | WARNING | Log level for this integration. |
| **Number of CH zones** | 1 | Central heating zones (1–6). |
| **HP slot mode** | split | How closed 2-hour Ariston buckets are stored (see [Energy](#heat-pump-energy-and-energy-dashboard)). |

Polling is intentionally conservative so the integration coexists with the Ariston app and other cloud clients.

## Platforms

The integration creates entities only for parameters your plant exposes. Typical Nimbus setups include:

- **Climate** — one entity per CH zone (preset modes such as summer/winter/off, heat/auto, target temperature).
- **Water heater** — DHW temperature and operation mode where supported.
- **Sensors** — temperatures, modes, programs, outside temperature, Wi‑Fi signal, COP/SCOP, HP “today” energy, and related values.
- **Switches, selects, binary sensors** — schedules, comfort functions, holiday mode, heat pump running state, and similar features when available.

Avoid enabling **`internet_weather`** on models that do not support it (can destabilise some boilers).

## Heat pump energy and Energy dashboard

Nimbus reports heat-pump electricity and heat output as **twelve 2-hour buckets per day** (`PlantMetering/GetData`). The integration:

1. Imports **closed** buckets from **CurrentDay** into hourly recorder statistics. Bins are placed by their position in the 12-slot list (position 0 is 00:00–02:00), so an unfilled slot cannot move the ones after it.
2. Reconciles **yesterday's earlier bins** from **PreviousDay**. The **22:00–00:00** bin is written only by its own handler, as one even split across 22:00 and 23:00. Today's bins are placed from their slot labels, so a 22:00–00:00 bin still listed at the start of CurrentDay cannot shift the rest of the day.
3. Keeps cumulative **`sum`** chains consistent when gaps or zero hours are repaired.

### Slot mode

| Mode | Behaviour |
|------|-----------|
| **split** (default) | Each closed 2-hour kWh total is split **evenly** across its two hours (better day profile on the Energy dashboard). |
| **verbatim** | The full bucket is stored on the **slot start** hour only. |

### Where the data lives

Long-term energy is stored as **external statistics**, not on the lifetime sensor entities:

- `ariston:<device> hp ch consumed energy lifetime`
- `ariston:<device> hp dhw consumed energy lifetime`
- `ariston:<device> hp ch produced energy lifetime`
- `ariston:<device> hp dhw produced energy lifetime`

(slugified from your integration **name**, e.g. `ariston:nimbus_hp_ch_consumed_energy_lifetime`.)

Check **Developer tools → Statistics** for these IDs after the first successful `hp_energy` poll (watch the log for `Imported … hourly HP energy rows` or `Reconciled yesterday PreviousDay slots`).

### Energy dashboard setup

1. Wait until the four `ariston:…` statistic series exist.
2. Under **Settings → Dashboards → Energy**, add **individual devices** using the **consumed** CH and DHW `ariston:…` statistics if you want heat-pump **electricity** breakdown alongside the grid.
3. Do **not** add the **produced** (heat output) series as grid consumption — that is thermal energy, not electricity.
4. Do **not** add the four **lifetime sensor** entities to Energy if you already use the `ariston:…` statistics (that double-counts kWh).

You can exclude the lifetime **sensor** entities from Recorder if you like; that does not block `ariston:…` external statistics.

**Today** sensors (`hp_*_today`) show running totals and 2-hour slot attributes for the app/UI; the Energy dashboard should use the hourly **external** statistics.

### Recorder and SCOP

The integration depends on **`recorder`**. Running and 365-day SCOP sensors read from those hourly statistics when available.

## Services

**`ariston.set_data`** — write parameters via entity context. See **Developer tools → Actions** or `custom_components/ariston/services.yaml` for fields.

Example:

```yaml
action: ariston.set_data
data:
  entity_id: climate.nimbus_zone1
  ch_comfort_temperature: 20.5
```

## Compatibility

| Status | Models |
|--------|--------|
| **Primary target** | Ariston Nimbus (Flex and related heat pumps using Nimbus metering) |
| **Reported working** | Clas Evo, Genus One (with BCH), Alteas One (without `internet_weather`) |
| **Use another integration** | Lydos, Velis, Lydos Hybrid — [ariston-aqua-remotethermo-home-assistant](https://github.com/chomupashchuk/ariston-aqua-remotethermo-home-assistant) |

If climate and DHW appear on the remotethermo home page, basic control will often work. Legacy boiler **energy** sensors (`ch_energy_today`, `ch_energy_this_month`, etc.) are **not** part of this Nimbus-focused build; use HP histogram statistics instead.

## Known issues

- **Unavailable entities** — cloud or gateway outages are retried with backoff; power-cycling the router or plant sometimes helps.
- **Stale or zero temperatures** — correct values in the Ariston app first, then restart the integration if needed.
- **Genus One DHW** — if DHW disappears after a boiler parameter change (e.g. menu parameter 228), restore the factory sensor configuration on the boiler.

## Support

- [Issue tracker](https://github.com/MersenneChris/ariston-integration/issues)
- Low-level API notes: [aristonremotethermo on PyPI](https://pypi.org/project/aristonremotethermo/) (related project; this integration embeds its own client)

## License

See `LICENSE.txt`. Provided as-is without warranty.
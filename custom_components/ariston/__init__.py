"""Support for Ariston."""
import asyncio
import logging
import re
from datetime import datetime, timedelta
from typing import Optional

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, ServiceCall
from homeassistant.util import slugify, dt as dt_util
from homeassistant.const import (
    ATTR_ENTITY_ID,
    CONF_NAME,
    CONF_PASSWORD,
    CONF_USERNAME,
    Platform,
)
_STATISTIC_MEAN_TYPE = None
_recorder_stats_import_error: Optional[Exception] = None
try:
    from homeassistant.components.recorder.statistics import (
        async_add_external_statistics,
        async_import_statistics,
        get_last_statistics,
    )
    from homeassistant.components.recorder.models import StatisticData, StatisticMetaData
    from homeassistant.components.recorder.models import StatisticMeanType as _StatisticMeanType
    from homeassistant.components.recorder import get_instance as _get_recorder_instance

    _STATISTIC_MEAN_TYPE = _StatisticMeanType
    _RECORDER_STATS_AVAILABLE = True
except Exception as ex:  # noqa: BLE001
    _recorder_stats_import_error = ex
    _RECORDER_STATS_AVAILABLE = False


def _sum_external_stat_metadata(
    display_name: str, statistic_id: str, source: str
) -> dict:
    """Build recorder metadata dict (HA 2025.10+ mean_type / unit_class)."""
    meta: dict = {
        "has_mean": False,
        "has_sum": True,
        "name": display_name,
        "source": source,
        "statistic_id": statistic_id,
        "unit_of_measurement": "kWh",
        # kWh must be unit class energy or the statistics and Energy pickers omit it.
        "unit_class": "energy",
    }
    if _STATISTIC_MEAN_TYPE is not None:
        meta["mean_type"] = _STATISTIC_MEAN_TYPE.NONE
    return meta


def _mean_entity_stat_metadata(statistic_id: str) -> dict:
    meta: dict = {
        "has_sum": False,
        "name": None,
        "source": "recorder",
        "statistic_id": statistic_id,
        "unit_of_measurement": "COP",
        "unit_class": None,
    }
    if _STATISTIC_MEAN_TYPE is not None:
        meta["mean_type"] = _STATISTIC_MEAN_TYPE.ARITHMETIC
    else:
        meta["has_mean"] = True
    return meta

from .ariston import AristonHandler
from .const import param_zoned

from .binary_sensor import binary_sensors_default
from .const import (
    DOMAIN,
    VALUE,
    DATA_ARISTON,
    DEVICES,
    SERVICE_SET_DATA,
    CONF_LOG,
    CONF_GW,
    CONF_PERIOD_SET,
    CONF_PERIOD_GET,
    CONF_MAX_SET_RETRIES,
    CONF_CH_ZONES,
    ZONED_PARAMS,
    PARAM_CH_MODE,
    PARAM_CH_SET_TEMPERATURE,
    PARAM_DHW_COMFORT_FUNCTION,
    PARAM_DHW_SET_TEMPERATURE,
    PARAM_MODE,
    PARAM_THERMAL_CLEANSE_CYCLE,
    PARAM_CH_AUTO_FUNCTION,
    PARAM_INTERNET_TIME,
    PARAM_INTERNET_WEATHER,
    PARAM_CHANGING_DATA,
    PARAM_VERSION,
    PARAM_THERMAL_CLEANSE_FUNCTION,
    PARAM_HP_CH_PRODUCED_TODAY,
    PARAM_HP_DHW_PRODUCED_TODAY,
    PARAM_HP_CH_CONSUMED_TODAY,
    PARAM_HP_DHW_CONSUMED_TODAY,
    PARAM_HP_CH_PRODUCED_LIFETIME,
    PARAM_HP_DHW_PRODUCED_LIFETIME,
    PARAM_HP_CH_CONSUMED_LIFETIME,
    PARAM_HP_DHW_CONSUMED_LIFETIME,
    PARAM_HP_TOTAL_COP,
    PARAM_HP_SCOP_RUNNING,
    PARAM_HP_SCOP_365D,
    CONF_HP_SLOT_MODE,
    HP_SLOT_MODE_SPLIT,
    HP_ENERGY_LIFETIME_PARAMS,
)
from .sensor import (
    hp_energy_entity_statistic_id,
    hp_energy_external_statistic_id,
    sensors_default,
)
from .switch import switches_default
from .select import selects_deafult

DEFAULT_NAME = "Ariston"
DEFAULT_MAX_RETRIES = 5
DEFAULT_PERIOD_GET = 30
DEFAULT_PERIOD_SET = 30

_LOGGER = logging.getLogger(__name__)

_HP_STATS_PARAMS = (
    PARAM_HP_CH_PRODUCED_TODAY,
    PARAM_HP_DHW_PRODUCED_TODAY,
    PARAM_HP_CH_CONSUMED_TODAY,
    PARAM_HP_DHW_CONSUMED_TODAY,
)

_HP_STATS_TARGET_PARAM = {
    PARAM_HP_CH_PRODUCED_TODAY: PARAM_HP_CH_PRODUCED_LIFETIME,
    PARAM_HP_DHW_PRODUCED_TODAY: PARAM_HP_DHW_PRODUCED_LIFETIME,
    PARAM_HP_CH_CONSUMED_TODAY: PARAM_HP_CH_CONSUMED_LIFETIME,
    PARAM_HP_DHW_CONSUMED_TODAY: PARAM_HP_DHW_CONSUMED_LIFETIME,
}

PLATFORMS = [
    Platform.CLIMATE,
    Platform.WATER_HEATER,
    Platform.SENSOR,
    Platform.BINARY_SENSOR,
    Platform.SWITCH,
    Platform.SELECT,
]


async def async_setup(hass: HomeAssistant, config: dict):
    """Set up the Ariston component."""
    hass.data.setdefault(DATA_ARISTON, {DEVICES: {}})
    return True


def _parse_slot_start_from_range(slot_label: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """Convert labels like '02-04 AM' into a datetime at the slot start.

    The Ariston API attaches the AM/PM marker to the END hour of each 2-hour slot:
      '10-12 PM' = 10:00-12:00 (ends at 12 PM / noon)
      '10-12 AM' = 22:00-00:00 (ends at 12 AM / midnight)
    We resolve the end hour to 24-hour time using its AM/PM, then subtract 2 hours.
    """
    match = re.match(r"^\s*(\d{1,2})\s*-\s*(\d{1,2})\s*([AP]M)\s*$", str(slot_label), re.IGNORECASE)
    if not match:
        return None

    end_hour = int(match.group(2))
    period = match.group(3).upper()

    if period == "PM" and end_hour != 12:
        end_hour += 12
    elif period == "AM" and end_hour == 12:
        end_hour = 0

    start_hour = (end_hour - 2) % 24

    if now is None:
        now = dt_util.now()
    return now.replace(hour=start_hour, minute=0, second=0, microsecond=0)


def _slot_start_from_index_or_label(slot_index: int, slot_label: str, now: Optional[datetime] = None) -> Optional[datetime]:
    """Resolve a CurrentDay bin to the clock hour named by its label.

    The attribute dict only keeps filled bins, and CurrentDay can still list
    yesterday's 22:00-00:00 bin first (`10-12 AM`). Placing that position at
    midnight stores last night on today's 00:00 and shifts every later bin
    by two hours. The label is the bin's own hours. List position is used
    only when the label does not parse.
    """
    parsed = _parse_slot_start_from_range(slot_label, now)
    if parsed is not None:
        return parsed

    if now is None:
        now = dt_util.now()
    if isinstance(slot_index, int) and 0 <= slot_index <= 11:
        start_hour = slot_index * 2
        return now.replace(hour=start_hour, minute=0, second=0, microsecond=0)
    return None


def _slot_ready_to_store(slot_start: datetime, now: datetime) -> bool:
    """Return True once a 2-hour bucket has ended.

    The 22:00-00:00 bucket is not stored from CurrentDay. Ariston fills that
    bin in about an hour after midnight, on the PreviousDay series.
    """
    return slot_start + timedelta(hours=2) <= now


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Set up Ariston from a config entry."""
    hass.data.setdefault(DATA_ARISTON, {DEVICES: {}})
    
    name = entry.data.get(CONF_NAME, DEFAULT_NAME)
    username = entry.data[CONF_USERNAME]
    password = entry.data[CONF_PASSWORD]
    gw = entry.data.get(CONF_GW, "")
    
    # Get options with defaults
    options = entry.options
    period_get = options.get(CONF_PERIOD_GET, DEFAULT_PERIOD_GET)
    period_set = options.get(CONF_PERIOD_SET, DEFAULT_PERIOD_SET)
    max_retries = options.get(CONF_MAX_SET_RETRIES, DEFAULT_MAX_RETRIES)
    logging_level = options.get(CONF_LOG, entry.data.get(CONF_LOG, "WARNING"))
    num_ch_zones = options.get(CONF_CH_ZONES, 1)
    
    # Use default sensors, binary_sensors, switches, and selectors for UI config
    binary_sensors = list(binary_sensors_default)
    # SCOP and some cost sensors are HA-side only; omit params the cloud API does not fetch.
    api_sensor_params = set(AristonHandler._SENSOR_LIST)
    sensors = [param for param in sensors_default if param in api_sensor_params]
    switches = list(switches_default)
    selectors = list(selects_deafult)
    
    _LOGGER.info("Setting up Ariston entry: name=%s, gw=%s", name, gw)

    api = AristonChecker(
        hass=hass,
        device=entry.data,
        name=name,
        username=username,
        password=password,
        sensors=sensors,
        binary_sensors=binary_sensors,
        switches=switches,
        selectors=selectors,
        gw=gw,
        logging=logging_level,
        period_set=period_set,
        period_get=period_get,
        retries=max_retries,
        num_ch_zones=num_ch_zones,
    )
    
    if _RECORDER_STATS_AVAILABLE:
        hp_slot_mode = options.get(CONF_HP_SLOT_MODE, HP_SLOT_MODE_SPLIT)
        _LOGGER.info("HP slot mode: %s", hp_slot_mode)
        imported_slots_by_stat_id = {}
        written_slot_kwh_by_stat_id = {}
        running_sum_by_stat_id = {}
        previous_last_bucket_notes = set()
        previous_day_reconcile_done = {}
        slot_label_shift_logged = set()
        open_slot_clear_checked = {}
        seeded_mean_stat_ids = set()

        def _statistic_id_from_param(sensor_param: str) -> str:
            sensor_name = sensors_default[sensor_param][0]
            return f"sensor.{slugify(f'{name} {sensor_name}')}"

        async def _query_stat_entries(statistic_id: str):
            try:
                return await _get_recorder_instance(hass).async_add_executor_job(
                    get_last_statistics, hass, 50, statistic_id, False, {"sum", "start"}
                )
            except Exception as ex:  # noqa: BLE001
                _LOGGER.warning("Could not query DB state for %s: %s", statistic_id, ex)
                return {}

        async def _init_stat_state(lifetime_param: str) -> float:
            """Seed running sum and already-imported starts from the recorder DB.

            Queried directly from the recorder DB so the state survives HA restarts.
            Returns the cumulative baseline from before today's midnight so today's
            elapsed slots can be rebuilt deterministically after restart.

            We intentionally do NOT pre-mark today's DB rows as imported because
            recorder may have written provisional hourly rows for an open 2-hour
            slot (for example 10:00 before 10-12 is closed). If we pre-mark those
            starts, the importer cannot overwrite them when the real slot value
            arrives, leaving stale state/sum rows.

            Falls back to 0.0 when no prior data exists (first-ever run).

            Why 50 entries: SPLIT mode writes up to 24 hourly records per day.
            Querying only 24 would return only today's records after a busy day,
            leaving prev_entries empty and resetting the baseline to 0.0 — which
            then overwrites the DB with wrong (lower) cumulative sums and corrupts
            the statistics table.
            """
            today_midnight_utc = dt_util.as_utc(
                dt_util.now().replace(hour=0, minute=0, second=0, microsecond=0)
            )
            today_midnight_ts = today_midnight_utc.timestamp()

            external_statistic_id = hp_energy_external_statistic_id(name, lifetime_param)
            legacy_entity_statistic_id = hp_energy_entity_statistic_id(name, lifetime_param)
            entries = []
            for statistic_id in (external_statistic_id, legacy_entity_statistic_id):
                last_stats = await _query_stat_entries(statistic_id)
                entries = last_stats.get(statistic_id, [])
                if entries:
                    break
            if not entries:
                return 0.0

            # 'start' may be a datetime or a float epoch depending on HA version.
            def _entry_ts(entry):
                s = entry.get("start")
                if s is None:
                    return float("inf")
                return s.timestamp() if hasattr(s, "timestamp") else float(s)

            # Seed baseline from the latest entry BEFORE local midnight so today's
            # rows are always recomputed from a stable pre-day anchor.
            valid_entries = [e for e in entries if _entry_ts(e) != float("inf") and e.get("sum") is not None]
            if not valid_entries:
                return 0.0

            previous_day_entries = [e for e in valid_entries if _entry_ts(e) < today_midnight_ts]
            baseline_sum = 0.0
            if previous_day_entries:
                previous_day_entries.sort(key=_entry_ts, reverse=True)
                baseline_sum = float(previous_day_entries[0].get("sum") or 0.0)

            latest_sum = float(max(valid_entries, key=_entry_ts).get("sum") or 0.0)
            today_rows = sum(1 for e in valid_entries if _entry_ts(e) >= today_midnight_ts)
            _LOGGER.debug(
                "DB baseline for %s: baseline_pre_midnight=%.6f, latest_sum_any_day=%.6f, existing_today_rows=%d",
                external_statistic_id,
                baseline_sum,
                latest_sum,
                today_rows,
            )
            return baseline_sum

        def _push_lifetime_sensor_value(lifetime_param: str, cumulative_kwh: float) -> None:
            sensor_values = api.ariston_api.sensor_values.get(lifetime_param)
            if not sensor_values:
                return
            sensor_values[VALUE] = cumulative_kwh

        history_migrated = asyncio.Event()
        import_lock = asyncio.Lock()

        def _set_recorder_busy(busy: bool) -> None:
            """Keep entity polls off the statistics tables while we write them."""
            hass.data.setdefault(DATA_ARISTON, {})["recorder_busy"] = busy

        def _hour_start_from_stat_row(row: dict) -> Optional[datetime]:
            start = row.get("start")
            if start is None:
                return None
            if isinstance(start, (int, float)):
                moment = dt_util.utc_from_timestamp(float(start))
            else:
                moment = dt_util.as_utc(start)
            return moment.replace(minute=0, second=0, microsecond=0)

        async def _async_fetch_hourly_statistics(
            statistic_id: str, start: Optional[datetime] = None
        ) -> list:
            from homeassistant.components.recorder.statistics import statistics_during_period

            period_start = start or datetime(2000, 1, 1, tzinfo=dt_util.UTC)

            def _query():
                return statistics_during_period(
                    hass,
                    period_start,
                    None,
                    {statistic_id},
                    "hour",
                    None,
                    {"change", "state", "sum"},
                )

            try:
                result = await _get_recorder_instance(hass).async_add_executor_job(_query)
            except Exception as ex:  # noqa: BLE001
                _LOGGER.warning("Could not read statistics for %s: %s", statistic_id, ex)
                return []
            return list(result.get(statistic_id) or [])

        async def _async_copy_legacy_hp_history(lifetime_param: str) -> None:
            """Copy hourly history from the old sensor statistic onto ariston:… 

            The Energy dashboard uses the change in sum. Old rows contribute that
            hourly change. Rows already stored on the new statistic (today's
            import) keep their own hourly value. The cumulative sum is rebuilt
            across the combined series so the dashboard does not jump.
            """
            external_statistic_id = hp_energy_external_statistic_id(name, lifetime_param)
            legacy_statistic_id = hp_energy_entity_statistic_id(name, lifetime_param)
            legacy_rows = await _async_fetch_hourly_statistics(legacy_statistic_id)
            external_rows = await _async_fetch_hourly_statistics(external_statistic_id)
            if not legacy_rows:
                _LOGGER.info(
                    "No hourly history on %s to copy",
                    legacy_statistic_id,
                )
                return

            hourly_kwh: dict[datetime, float] = {}
            for row in legacy_rows:
                start = _hour_start_from_stat_row(row)
                if start is None or row.get("change") is None:
                    continue
                hourly_kwh[start] = float(row["change"])

            external_starts = set()
            for row in external_rows:
                start = _hour_start_from_stat_row(row)
                if start is None:
                    continue
                external_starts.add(start)
                if row.get("state") is not None:
                    hourly_kwh[start] = float(row["state"])
                elif row.get("change") is not None:
                    hourly_kwh[start] = float(row["change"])

            missing = [start for start in hourly_kwh if start not in external_starts]
            if not missing:
                _LOGGER.info(
                    "HP energy history already copied to %s",
                    external_statistic_id,
                )
                return

            cumulative = 0.0
            payload = []
            for start in sorted(hourly_kwh):
                kwh = round(hourly_kwh[start], 6)
                cumulative = round(cumulative + kwh, 6)
                payload.append({"start": start, "state": kwh, "sum": cumulative})

            metadata = _sum_external_stat_metadata(
                f"{name} hourly {sensors_default[lifetime_param][0]}",
                external_statistic_id,
                DOMAIN,
            )
            # Queue the rows and yield. Joining the recorder after every chunk
            # stalls Home Assistant while entity polls are also reading statistics.
            for offset in range(0, len(payload), 500):
                chunk = payload[offset : offset + 500]
                async_add_external_statistics(hass, metadata, chunk)
                await asyncio.sleep(0)
            await _get_recorder_instance(hass).async_block_till_done()

            running_sum_by_stat_id.pop(external_statistic_id, None)
            _LOGGER.info(
                "Copied %d historical hours from %s to %s (total sum %.3f kWh)",
                len(missing),
                legacy_statistic_id,
                external_statistic_id,
                cumulative,
            )

        async def _async_repair_external_sum_chain(lifetime_param: str) -> None:
            """Rebuild cumulative sums from the stored hourly amounts.

            The chart plots the change in sum. A rewrite of an earlier hour used
            the end-of-day total as its base, so 00:00 jumped by the whole
            history while the stored hourly amount (state) stayed the even split.
            """
            external_statistic_id = hp_energy_external_statistic_id(name, lifetime_param)
            rows = await _async_fetch_hourly_statistics(external_statistic_id)
            points = []
            for row in rows:
                start = _hour_start_from_stat_row(row)
                if start is None:
                    continue
                hourly = row.get("state")
                if hourly is None:
                    _LOGGER.warning(
                        "Cannot repair %s; hour %s has no stored amount",
                        external_statistic_id,
                        start,
                    )
                    return
                recorded_sum = row.get("sum")
                points.append(
                    (start, float(hourly), None if recorded_sum is None else float(recorded_sum))
                )
            points.sort(key=lambda item: item[0])
            if not points:
                return

            previous_sum = 0.0
            broken = False
            for _start, hourly, recorded_sum in points:
                expected = round(previous_sum + hourly, 6)
                if recorded_sum is None or abs(recorded_sum - expected) > 0.001:
                    broken = True
                    break
                previous_sum = expected
            if not broken:
                return

            cumulative = 0.0
            payload = []
            for start, hourly, _recorded_sum in points:
                hourly = round(hourly, 6)
                cumulative = round(cumulative + hourly, 6)
                payload.append({"start": start, "state": hourly, "sum": cumulative})

            metadata = _sum_external_stat_metadata(
                f"{name} hourly {sensors_default[lifetime_param][0]}",
                external_statistic_id,
                DOMAIN,
            )
            for offset in range(0, len(payload), 500):
                async_add_external_statistics(hass, metadata, payload[offset : offset + 500])
                await asyncio.sleep(0)
            await _get_recorder_instance(hass).async_block_till_done()
            running_sum_by_stat_id.pop(external_statistic_id, None)
            _LOGGER.info(
                "Rebuilt cumulative sum for %s from %d hourly amounts (total %.3f kWh)",
                external_statistic_id,
                len(payload),
                cumulative,
            )

        async def _async_migrate_legacy_hp_history() -> None:
            _set_recorder_busy(True)
            try:
                for _ in range(60):
                    if "recorder" in hass.config.components:
                        break
                    await asyncio.sleep(5)
                else:
                    _LOGGER.warning(
                        "Skipped copying HP energy history; recorder was not ready"
                    )
                    return
                for lifetime_param in HP_ENERGY_LIFETIME_PARAMS:
                    try:
                        await _async_copy_legacy_hp_history(lifetime_param)
                    except Exception as ex:  # noqa: BLE001
                        _LOGGER.error(
                            "Failed to copy HP energy history for %s: %s",
                            lifetime_param,
                            ex,
                        )
                    try:
                        await _async_repair_external_sum_chain(lifetime_param)
                    except Exception as ex:  # noqa: BLE001
                        _LOGGER.error(
                            "Failed to repair HP energy sums for %s: %s",
                            lifetime_param,
                            ex,
                        )
            finally:
                _set_recorder_busy(False)
                history_migrated.set()

        def _utc_hour(moment: datetime) -> datetime:
            return dt_util.as_utc(moment).replace(minute=0, second=0, microsecond=0)

        async def _async_apply_previous_day_slot_reconciliation(
            sensor_data: dict, lifetime_param: str, now: datetime
        ) -> None:
            """Repair yesterday's closed bins from Ariston's PreviousDay series.

            CurrentDay only covers today, so a missed import (for example 16:00-18:00)
            would otherwise stay at zero. Slots 0-10 are 00:00-20:00 local; slot 11 is
            handled separately so 22:00-00:00 keeps its dedicated path.
            """
            points = (sensor_data or {}).get("previous_day_slots")
            external_statistic_id = hp_energy_external_statistic_id(name, lifetime_param)
            yesterday = (now - timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            reconcile_key = (
                yesterday.date().isoformat(),
                tuple(
                    None
                    if not isinstance(points, list) or slot_index >= len(points)
                    or points[slot_index] is None
                    else round(float(points[slot_index]), 6)
                    for slot_index in range(11)
                ),
            )
            if previous_day_reconcile_done.get(external_statistic_id) == reconcile_key:
                return
            if not isinstance(points, list) or len(points) < 11:
                return

            overrides: dict[datetime, float] = {}
            repaired_slots = []
            earliest_slot_start: Optional[datetime] = None
            for slot_index in range(11):
                if points[slot_index] is None:
                    continue
                try:
                    slot_value = round(float(points[slot_index]), 6)
                except (TypeError, ValueError):
                    continue
                if slot_value < 0:
                    continue
                slot_start = yesterday.replace(hour=slot_index * 2)
                hour0 = _utc_hour(slot_start)
                if earliest_slot_start is None or hour0 < earliest_slot_start:
                    earliest_slot_start = hour0
                if hp_slot_mode == HP_SLOT_MODE_SPLIT:
                    hour1 = _utc_hour(slot_start + timedelta(hours=1))
                    repaired_slots.append((slot_index, slot_value, hour0, hour1))
                else:
                    repaired_slots.append((slot_index, slot_value, hour0, None))

            if not repaired_slots:
                previous_day_reconcile_done[external_statistic_id] = reconcile_key
                return

            fetch_from = (earliest_slot_start or _utc_hour(yesterday)) - timedelta(
                hours=2
            )
            rows = await _async_fetch_hourly_statistics(external_statistic_id, fetch_from)
            recorded: dict[datetime, tuple[Optional[float], Optional[float]]] = {}
            for row in rows:
                start = _hour_start_from_stat_row(row)
                if start is None:
                    continue
                # `change` is this hour's sum minus the previous hour's sum. When that
                # step is negative the cumulative sum is already wrong; it is not
                # energy to store. Only the stored hourly amount (state) is.
                hourly = row.get("state")
                recorded_sum = row.get("sum")
                recorded[start] = (
                    None if hourly is None else float(hourly),
                    None if recorded_sum is None else float(recorded_sum),
                )

            for slot_index, slot_value, hour0, hour1 in repaired_slots:
                if hp_slot_mode == HP_SLOT_MODE_SPLIT:
                    h0 = recorded.get(hour0, (None, None))[0]
                    h1 = recorded.get(hour1, (None, None))[0]
                    logged = round((h0 or 0.0) + (h1 or 0.0), 6)
                    if abs(logged - slot_value) <= 0.001:
                        continue
                    half_value = round(slot_value / 2, 6)
                    overrides[hour0] = half_value
                    overrides[hour1] = half_value
                else:
                    logged = recorded.get(hour0, (None, None))[0] or 0.0
                    if abs(logged - slot_value) <= 0.001:
                        continue
                    overrides[hour0] = slot_value

            if not overrides:
                previous_day_reconcile_done[external_statistic_id] = reconcile_key
                return

            baseline_sum = None
            baseline_start = None
            earliest = min(overrides)
            later: dict[datetime, tuple[float, Optional[float]]] = {}
            for start, (hourly, recorded_sum) in recorded.items():
                if start < earliest:
                    if recorded_sum is not None and (
                        baseline_start is None or start > baseline_start
                    ):
                        baseline_sum = recorded_sum
                        baseline_start = start
                    continue
                if hourly is None:
                    continue
                later[start] = (hourly, recorded_sum)

            if baseline_sum is None:
                _LOGGER.warning(
                    "Cannot reconcile yesterday slots on %s; no stored sum before %s",
                    external_statistic_id,
                    earliest.isoformat(),
                )
                return

            states = {start: hourly for start, (hourly, _recorded) in later.items()}
            states.update(overrides)
            yesterday_last = _utc_hour(yesterday.replace(hour=23))

            running = round(float(baseline_sum), 6)
            pre_midnight_sum = running
            payload = []
            unchanged = True
            for start in sorted(states):
                hourly = round(float(states[start]), 6)
                running = round(running + hourly, 6)
                if start <= yesterday_last:
                    pre_midnight_sum = running
                existing = later.get(start)
                if (
                    start in overrides
                    or existing is None
                    or abs(existing[0] - hourly) > 0.001
                    or existing[1] is None
                    or abs(existing[1] - running) > 0.001
                ):
                    unchanged = False
                payload.append({"start": start, "state": hourly, "sum": running})

            if unchanged:
                previous_day_reconcile_done[external_statistic_id] = reconcile_key
                return

            metadata = _sum_external_stat_metadata(
                f"{name} hourly {sensors_default[lifetime_param][0]}",
                external_statistic_id,
                DOMAIN,
            )
            async_add_external_statistics(hass, metadata, payload)
            await _get_recorder_instance(hass).async_block_till_done()
            previous_day_reconcile_done[external_statistic_id] = reconcile_key
            if imported_slots_by_stat_id.get(external_statistic_id):
                running_sum_by_stat_id[external_statistic_id] = running
            else:
                running_sum_by_stat_id[external_statistic_id] = pre_midnight_sum
            _LOGGER.info(
                "Reconciled yesterday PreviousDay slots on %s (%d hour(s) patched, "
                "latest sum %.3f)",
                external_statistic_id,
                len(overrides),
                running,
            )

        async def _async_apply_previous_day_last_bucket(
            sensor_data: dict, lifetime_param: str, now: datetime
        ) -> None:
            """Insert yesterday's 22:00-00:00 bucket from the PreviousDay series.

            That bin is not in CurrentDay during the evening, and by midnight
            CurrentDay has rolled. Ariston publishes it on PreviousDay about an
            hour after midnight. The two hours are inserted ahead of today and
            every later sum moves forward by the same amount, so today's bars
            stay the same size.
            """
            points = (sensor_data or {}).get("previous_day_slots")
            external_statistic_id = hp_energy_external_statistic_id(name, lifetime_param)
            yesterday = (now - timedelta(days=1)).replace(
                hour=0, minute=0, second=0, microsecond=0
            )
            note_key = (external_statistic_id, yesterday.date().isoformat())
            if not isinstance(points, list) or len(points) < 12 or points[11] is None:
                if note_key not in previous_last_bucket_notes:
                    previous_last_bucket_notes.add(note_key)
                    _LOGGER.info(
                        "Yesterday 22:00-00:00 for %s is not in Ariston previous-day data yet",
                        external_statistic_id,
                    )
                return

            try:
                slot_value = round(float(points[11]), 6)
            except (TypeError, ValueError):
                return
            if slot_value < 0:
                return

            slot_start = yesterday.replace(hour=22)
            hour0 = _utc_hour(slot_start)
            hour1 = _utc_hour(slot_start + timedelta(hours=1))
            rows = await _async_fetch_hourly_statistics(
                external_statistic_id, _utc_hour(yesterday.replace(hour=20))
            )
            baseline_sum = None
            baseline_start = None
            later = {}
            for row in rows:
                start = _hour_start_from_stat_row(row)
                if start is None:
                    continue
                recorded_sum = row.get("sum")
                recorded_sum = None if recorded_sum is None else float(recorded_sum)
                if start < hour0:
                    if recorded_sum is not None and (
                        baseline_start is None or start > baseline_start
                    ):
                        baseline_sum = recorded_sum
                        baseline_start = start
                    continue
                hourly = row.get("state")
                if hourly is None:
                    continue
                later[start] = (float(hourly), recorded_sum)
            if baseline_sum is None:
                if note_key not in previous_last_bucket_notes:
                    previous_last_bucket_notes.add(note_key)
                    _LOGGER.warning(
                        "Cannot place yesterday 22:00-00:00 on %s; no stored sum before 22:00",
                        external_statistic_id,
                    )
                return

            if hp_slot_mode == HP_SLOT_MODE_SPLIT:
                half_value = round(slot_value / 2, 6)
                overrides = {hour0: half_value, hour1: half_value}
            else:
                overrides = {hour0: slot_value}
            states = {start: hourly for start, (hourly, _recorded) in later.items()}
            states.update(overrides)

            running = round(float(baseline_sum), 6)
            pre_midnight_sum = running
            payload = []
            unchanged = True
            for start in sorted(states):
                hourly = round(float(states[start]), 6)
                running = round(running + hourly, 6)
                if start <= hour1:
                    pre_midnight_sum = running
                existing = later.get(start)
                if (
                    existing is None
                    or abs(existing[0] - hourly) > 0.001
                    or existing[1] is None
                    or abs(existing[1] - running) > 0.001
                ):
                    unchanged = False
                payload.append({"start": start, "state": hourly, "sum": running})

            if unchanged:
                return

            metadata = _sum_external_stat_metadata(
                f"{name} hourly {sensors_default[lifetime_param][0]}",
                external_statistic_id,
                DOMAIN,
            )
            async_add_external_statistics(hass, metadata, payload)
            await _get_recorder_instance(hass).async_block_till_done()
            # Today's rows were shifted in the database. If this session already
            # imported them, keep that memory and continue from the new end sum.
            # Otherwise today's import rebuilds those hours from the pre-midnight sum.
            if imported_slots_by_stat_id.get(external_statistic_id):
                running_sum_by_stat_id[external_statistic_id] = running
            else:
                running_sum_by_stat_id[external_statistic_id] = pre_midnight_sum
            if hp_slot_mode == HP_SLOT_MODE_SPLIT:
                _LOGGER.info(
                    "Stored yesterday 22:00-00:00 on %s as %.3f kWh "
                    "split across the two hours (latest sum %.3f)",
                    external_statistic_id,
                    slot_value,
                    running,
                )
            else:
                _LOGGER.info(
                    "Stored yesterday 22:00-00:00 on %s as %.3f kWh (latest sum %.3f)",
                    external_statistic_id,
                    slot_value,
                    running,
                )

        async def _async_import_hp_slot_statistics(changed_data: dict):
            await history_migrated.wait()
            if import_lock.locked():
                return
            await import_lock.acquire()
            _set_recorder_busy(True)
            try:
                await _async_import_hp_slot_statistics_locked(changed_data)
            finally:
                _set_recorder_busy(False)
                import_lock.release()

        async def _async_import_hp_slot_statistics_locked(changed_data: dict):
            if "recorder" not in hass.config.components:
                _LOGGER.warning(
                    "HP energy import skipped: recorder component not loaded yet"
                )
                return

            if not any(sensor in changed_data for sensor in _HP_STATS_PARAMS):
                return

            _LOGGER.info("HP energy statistics import running")
            sensor_values = api.ariston_api.sensor_values
            imported_any = False

            for sensor_param in _HP_STATS_PARAMS:
                sensor_data = sensor_values.get(sensor_param, {})
                now = dt_util.now()
                lifetime_param = _HP_STATS_TARGET_PARAM.get(sensor_param, sensor_param)
                try:
                    await _async_apply_previous_day_slot_reconciliation(
                        sensor_data, lifetime_param, now
                    )
                except Exception as ex:  # noqa: BLE001
                    _LOGGER.error(
                        "Failed to reconcile yesterday slots for %s: %s",
                        lifetime_param,
                        ex,
                    )
                try:
                    await _async_apply_previous_day_last_bucket(
                        sensor_data, lifetime_param, now
                    )
                except Exception as ex:  # noqa: BLE001
                    _LOGGER.error(
                        "Failed to store yesterday 22:00-00:00 for %s: %s",
                        lifetime_param,
                        ex,
                    )

                attributes = sensor_data.get("attributes") or {}
                if not isinstance(attributes, dict):
                    continue

                slot_points = []
                label_mismatches = []
                current_slots = sensor_data.get("current_day_slots")
                if isinstance(current_slots, list) and len(current_slots) >= 12:
                    # Position 0 is 00:00-02:00, position 1 is 02:00-04:00 and
                    # so on. Position 11 is 22:00-00:00, which is not closed
                    # until midnight and is written by the PreviousDay handler.
                    # Unfilled bins stay None, so they keep their position.
                    for position in range(0, 12):
                        raw_slot = current_slots[position]
                        if raw_slot is None:
                            continue
                        try:
                            slot_value = float(raw_slot)
                        except (TypeError, ValueError):
                            continue
                        if slot_value < 0:
                            continue
                        slot_start = now.replace(
                            hour=position * 2,
                            minute=0,
                            second=0,
                            microsecond=0,
                        )
                        if not _slot_ready_to_store(slot_start, now):
                            continue
                        slot_points.append((slot_start, slot_value))
                    attributes = {}
                for slot_index, (key, raw_value) in enumerate(attributes.items()):
                    label_start = _parse_slot_start_from_range(str(key), now)
                    if (
                        label_start is not None
                        and slot_index <= 11
                        and label_start.hour != slot_index * 2
                    ):
                        label_mismatches.append(
                            f"{key} is {label_start.hour:02d}:00"
                        )
                    slot_start = _slot_start_from_index_or_label(slot_index, key, now)
                    if slot_start is None:
                        continue

                    # Still-open buckets stay out. 22:00-00:00 on CurrentDay is
                    # yesterday's bin until midnight; PreviousDay writes it.
                    if not _slot_ready_to_store(slot_start, now):
                        continue

                    try:
                        slot_value = float(raw_value)
                    except (TypeError, ValueError):
                        continue
                    if slot_value < 0:
                        continue
                    slot_points.append((slot_start, slot_value))

                slot_points.sort(key=lambda item: item[0])

                external_statistic_id = hp_energy_external_statistic_id(name, lifetime_param)
                if label_mismatches and external_statistic_id not in slot_label_shift_logged:
                    slot_label_shift_logged.add(external_statistic_id)
                    _LOGGER.info(
                        "CurrentDay bins on %s follow their labels, not list position: %s",
                        external_statistic_id,
                        ", ".join(label_mismatches),
                    )
                imported_starts = imported_slots_by_stat_id.setdefault(
                    external_statistic_id, set()
                )

                if external_statistic_id not in running_sum_by_stat_id:
                    running_sum_by_stat_id[external_statistic_id] = await _init_stat_state(
                        lifetime_param
                    )

                stats_payload = []
                pending_keys = []
                pending_slot_writes = {}
                pending_sum = running_sum_by_stat_id[external_statistic_id]
                seen_starts = set()
                written_slots = written_slot_kwh_by_stat_id.setdefault(
                    external_statistic_id, {}
                )
                # Ariston reports a bin that has just closed as 0 until it has
                # filled it in, about an hour later. A slot written as 0 must
                # be corrected when the real figure arrives. When any slot
                # already written this session now has a different value,
                # rewrite today's closed slots from the pre-midnight sum so
                # the sum chain stays consistent.
                correcting = any(
                    written_slots.get(start.isoformat()) is not None
                    and abs(written_slots[start.isoformat()] - value) > 1e-6
                    for start, value in slot_points
                )
                if correcting:
                    pending_sum = await _init_stat_state(lifetime_param)
                    running_sum_by_stat_id[external_statistic_id] = pending_sum
                    _LOGGER.info(
                        "Ariston revised a closed HP energy bin on %s; "
                        "rewriting today's closed slots",
                        external_statistic_id,
                    )
                for slot_start, slot_value in slot_points:
                    slot_key = slot_start.isoformat()
                    previous_value = written_slots.get(slot_key)
                    if (
                        not correcting
                        and previous_value is not None
                        and abs(previous_value - slot_value) <= 1e-6
                    ):
                        continue

                    if hp_slot_mode == HP_SLOT_MODE_SPLIT:
                        # Divide the 2-hour bucket evenly across two 1-hour records.
                        half_value = round(slot_value / 2, 6)
                        wrote_hour = False
                        for offset_hours in (0, 1):
                            hour_start = dt_util.as_utc(
                                slot_start + timedelta(hours=offset_hours)
                            ).replace(minute=0, second=0, microsecond=0)
                            hour_key = hour_start.isoformat()
                            if hour_key in seen_starts or (
                                not correcting and hour_key in imported_starts
                            ):
                                continue
                            pending_sum = round(pending_sum + half_value, 6)
                            seen_starts.add(hour_key)
                            pending_keys.append(hour_key)
                            wrote_hour = True
                            stats_payload.append(
                                {
                                    "start": hour_start,
                                    "state": half_value,
                                    "sum": pending_sum,
                                }
                            )
                        if wrote_hour:
                            pending_slot_writes[slot_key] = slot_value
                    else:
                        # Verbatim: one record at the slot start with the full value.
                        hour_start = dt_util.as_utc(slot_start).replace(
                            minute=0, second=0, microsecond=0
                        )
                        hour_key = hour_start.isoformat()
                        if hour_key in seen_starts or (
                            not correcting and hour_key in imported_starts
                        ):
                            continue
                        pending_sum = round(pending_sum + slot_value, 6)
                        seen_starts.add(hour_key)
                        pending_keys.append(hour_key)
                        pending_slot_writes[slot_key] = slot_value
                        stats_payload.append(
                            {
                                "start": hour_start,
                                "state": slot_value,
                                "sum": pending_sum,
                            }
                        )

                # A +2h shift parks the latest closed bin in the still-open
                # slot. That slot is not written above, so drop a non-zero
                # state there. Do not mark the hour imported: the real bin
                # has to be able to replace the zero once the slot closes.
                open_local = now.replace(
                    hour=(now.hour // 2) * 2,
                    minute=0,
                    second=0,
                    microsecond=0,
                )
                if (
                    not _slot_ready_to_store(open_local, now)
                    and open_slot_clear_checked.get(external_statistic_id)
                    != _utc_hour(open_local).isoformat()
                ):
                    offsets = (0, 1) if hp_slot_mode == HP_SLOT_MODE_SPLIT else (0,)
                    open_hours = [
                        _utc_hour(open_local + timedelta(hours=offset))
                        for offset in offsets
                    ]
                    open_rows = await _async_fetch_hourly_statistics(
                        external_statistic_id,
                        open_hours[0] - timedelta(hours=1),
                    )
                    open_state = {}
                    anchor = None
                    anchor_start = None
                    for row in stats_payload:
                        if row["start"] < open_hours[0] and (
                            anchor_start is None or row["start"] > anchor_start
                        ):
                            anchor = row["sum"]
                            anchor_start = row["start"]
                    anchor_from_payload = anchor is not None
                    for row in open_rows:
                        start = _hour_start_from_stat_row(row)
                        if start is None:
                            continue
                        if start in open_hours and row.get("state") is not None:
                            open_state[start] = float(row["state"])
                        if (
                            not anchor_from_payload
                            and start < open_hours[0]
                            and row.get("sum") is not None
                            and (anchor_start is None or start > anchor_start)
                        ):
                            anchor = float(row["sum"])
                            anchor_start = start
                    if anchor is None:
                        anchor = pending_sum
                    cleared_open = False
                    for start in open_hours:
                        state = open_state.get(start)
                        if state is None or abs(state) <= 0.001:
                            continue
                        if start.isoformat() in seen_starts:
                            continue
                        stats_payload.append(
                            {"start": start, "state": 0.0, "sum": anchor}
                        )
                        cleared_open = True
                        _LOGGER.info(
                            "Cleared %.3f kWh from the still-open slot at %s on %s",
                            state,
                            start.isoformat(),
                            external_statistic_id,
                        )
                    if cleared_open:
                        pending_sum = anchor
                    else:
                        open_slot_clear_checked[external_statistic_id] = open_hours[
                            0
                        ].isoformat()

                if not stats_payload:
                    _LOGGER.debug(
                        "HP energy import: no new hourly rows for %s (%d closed slots)",
                        external_statistic_id,
                        len(slot_points),
                    )
                    continue

                metadata = _sum_external_stat_metadata(
                    f"{name} hourly {sensors_default[lifetime_param][0]}",
                    external_statistic_id,
                    DOMAIN,
                )
                stats_payload.sort(key=lambda row: row["start"])
                try:
                    async_add_external_statistics(hass, metadata, stats_payload)
                    await _get_recorder_instance(hass).async_block_till_done()
                    stored = await _query_stat_entries(external_statistic_id)
                    stored_rows = stored.get(external_statistic_id, [])
                except Exception as ex:  # noqa: BLE001
                    _LOGGER.error(
                        "Failed to import HP energy statistics to %s: %s",
                        external_statistic_id,
                        ex,
                    )
                    continue
                if not stored_rows:
                    _LOGGER.error(
                        "Recorder did not store %s. Search the log for "
                        "'ImportStatisticsTask' or 'duplicated statistic'. "
                        "These hours will be retried on the next hp_energy poll",
                        external_statistic_id,
                    )
                    continue
                running_sum_by_stat_id[external_statistic_id] = pending_sum
                imported_starts.update(pending_keys)
                written_slots.update(pending_slot_writes)
                _LOGGER.info(
                    "Imported %d hourly HP energy rows to %s (latest sum %s)",
                    len(stats_payload),
                    external_statistic_id,
                    stored_rows[0].get("sum"),
                )
                imported_any = True
                _push_lifetime_sensor_value(
                    lifetime_param, running_sum_by_stat_id[external_statistic_id]
                )

            if not imported_any:
                _LOGGER.info(
                    "HP energy statistics import finished; no new closed slots to write"
                )

        def _safe_float(value):
            try:
                return float(value)
            except (TypeError, ValueError):
                return None

        async def _async_seed_scop_metadata(_changed_data: dict):
            """Create SCOP statistics metadata lazily via one seeded sample.

            Recorder creates metadata when first statistics are imported. This
            avoids manual SQL before running historical backfills.
            """
            if "recorder" not in hass.config.components:
                return

            # Seed with the currently available total COP ratio.
            seed_value = _safe_float(api.ariston_api.sensor_values.get(PARAM_HP_TOTAL_COP, {}).get("value"))
            if seed_value is None or seed_value <= 0:
                return

            seed_start = dt_util.as_utc(dt_util.now().replace(minute=0, second=0, microsecond=0))

            for scop_param in (PARAM_HP_SCOP_RUNNING, PARAM_HP_SCOP_365D):
                statistic_id = _statistic_id_from_param(scop_param)
                if statistic_id in seeded_mean_stat_ids:
                    continue

                try:
                    last_stats = await _get_recorder_instance(hass).async_add_executor_job(
                        get_last_statistics, hass, 1, statistic_id, False, {"mean", "start"}
                    )
                except Exception as ex:  # noqa: BLE001
                    _LOGGER.debug("Could not check SCOP statistics for %s: %s", statistic_id, ex)
                    continue

                if last_stats.get(statistic_id):
                    seeded_mean_stat_ids.add(statistic_id)
                    continue

                metadata = _mean_entity_stat_metadata(statistic_id)
                async_import_statistics(
                    hass,
                    metadata,
                    [
                        {
                            "start": seed_start,
                            "mean": round(seed_value, 3),
                            "min": round(seed_value, 3),
                            "max": round(seed_value, 3),
                        }
                    ],
                )
                seeded_mean_stat_ids.add(statistic_id)
                _LOGGER.info("Seeded statistics metadata for %s", statistic_id)

        def _schedule_recorder_tasks(changed_data, *_args, **_kwargs):
            try:
                hass.create_task(_async_import_hp_slot_statistics(changed_data))
                hass.create_task(_async_seed_scop_metadata(changed_data))
            except Exception as ex:  # noqa: BLE001
                _LOGGER.error("Failed to schedule HP energy statistics import: %s", ex)

        api.ariston_api.subscribe_sensors(_schedule_recorder_tasks)

        async def _async_bootstrap_hp_energy_import():
            """Import closed slots once recorder and the first HP energy payload are ready."""
            for _ in range(24):
                if "recorder" not in hass.config.components:
                    await asyncio.sleep(5)
                    continue
                if not api.ariston_api.available:
                    await asyncio.sleep(5)
                    continue
                has_slot_attrs = any(
                    (api.ariston_api.sensor_values.get(param, {}).get("attributes") or {})
                    for param in _HP_STATS_PARAMS
                )
                if not has_slot_attrs:
                    await asyncio.sleep(5)
                    continue
                await _async_import_hp_slot_statistics(dict.fromkeys(_HP_STATS_PARAMS, True))
                return
            _LOGGER.warning(
                "HP energy statistics bootstrap timed out; imports will run on next slot update"
            )

        hass.async_create_task(_async_migrate_legacy_hp_history())
        hass.async_create_task(_async_bootstrap_hp_energy_import())

        external_energy_stat_ids = [
            hp_energy_external_statistic_id(name, param) for param in HP_ENERGY_LIFETIME_PARAMS
        ]
        _LOGGER.info(
            "HP energy hourly statistics (external, importer-owned): %s",
            ", ".join(external_energy_stat_ids),
        )
    else:
        _LOGGER.error(
            "Recorder statistics helpers are unavailable; HP energy import is disabled: %s",
            _recorder_stats_import_error,
        )

    # Start polling after HP statistics subscriber is registered.
    api.ariston_api.start()
    _LOGGER.info("Ariston API started for %s", name)

    climates = []
    for zone in range(1, num_ch_zones + 1):
        climates.append(f'{name} Zone{zone}')
    
    def update_list(updated_list):
        if updated_list:
            if param in updated_list:
                updated_list.remove(param)
                for zone in range(1, num_ch_zones + 1):
                    updated_list.append(param_zoned(param, zone))
    
    params_temp = set()
    if sensors:
        params_temp.update(sensors)
    if binary_sensors:
        params_temp.update(binary_sensors)
    if switches:
        params_temp.update(switches)
    if selectors:
        params_temp.update(selectors)
    params = params_temp.intersection(ZONED_PARAMS)
    for param in params:
        update_list(switches)
        update_list(binary_sensors)
        update_list(sensors)
        update_list(selectors)
    
    # Store device
    hass.data[DATA_ARISTON][DEVICES][name] = AristonDevice(api, entry.data)
    _LOGGER.info("Stored Ariston device: %s", name)
    
    # Forward entry setup to platforms
    _LOGGER.info("Forwarding entry to platforms: %s", ", ".join(p.value for p in PLATFORMS))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    _LOGGER.info("Platforms setup forwarded for %s", name)
    
    # Register service
    async def set_ariston_data(call: ServiceCall):
        """Handle the service call to set the data."""
        entity_id = call.data.get(ATTR_ENTITY_ID, "")

        try:
            domain = entity_id.split(".")[0]
        except:
            _LOGGER.warning("Invalid entity_id domain for Ariston")
            raise Exception("Invalid entity_id domain for Ariston")
        if domain.lower() not in {"climate", "water_heater"}:
            _LOGGER.warning("Invalid entity_id domain for Ariston")
            raise Exception("Invalid entity_id domain for Ariston")
        try:
            device_id = entity_id.split(".")[1]
        except:
            _LOGGER.warning("Invalid entity_id device for Ariston")
            raise Exception("Invalid entity_id device for Ariston")

        api_name = api.name.replace(' ', '_').lower()
        if re.search(f'{api_name}_zone[1-9]$', device_id.lower()) or api_name == device_id.lower():
            parameter_list = {}

            params_to_set = {
                PARAM_MODE,
                PARAM_CH_MODE,
                PARAM_CH_SET_TEMPERATURE,
                PARAM_CH_AUTO_FUNCTION,
                PARAM_DHW_SET_TEMPERATURE,
                PARAM_DHW_COMFORT_FUNCTION,
                PARAM_THERMAL_CLEANSE_CYCLE,
                PARAM_THERMAL_CLEANSE_FUNCTION,
                PARAM_INTERNET_TIME,
                PARAM_INTERNET_WEATHER,
            }
            
            set_zoned_params = []
            for param in params_to_set:
                if param in ZONED_PARAMS:
                    for zone in range(1, num_ch_zones + 1):
                        set_zoned_params.append(param_zoned(param, zone))
                else:
                    set_zoned_params.append(param)

            for param in set_zoned_params:
                data = call.data.get(param, "")
                if data != "":
                    parameter_list[param] = str(data)

            _LOGGER.debug("Ariston device found, data to check and send")

            await hass.async_add_executor_job(api.ariston_api.set_http_data, **parameter_list)
            return
        
        raise Exception("Corresponding entity_id for Ariston not found")
    
    hass.services.async_register(DOMAIN, SERVICE_SET_DATA, set_ariston_data)
    
    # Register update listener for options
    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    
    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Unload a config entry."""
    name = entry.data.get(CONF_NAME, DEFAULT_NAME)
    
    # Stop the API
    if name in hass.data[DATA_ARISTON][DEVICES]:
        device = hass.data[DATA_ARISTON][DEVICES][name]
        device.api.ariston_api.stop()
        hass.data[DATA_ARISTON][DEVICES].pop(name)
    
    # Unload platforms
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    
    return unload_ok


async def async_reload_entry(hass: HomeAssistant, entry: ConfigEntry):
    """Reload config entry."""
    await async_unload_entry(hass, entry)
    await async_setup_entry(hass, entry)


class AristonChecker:
    """Ariston checker"""

    def __init__(
        self,
        hass,
        device,
        name,
        username,
        password,
        sensors,
        binary_sensors,
        switches,
        selectors,
        logging,
        gw,
        period_set,
        period_get,
        retries,
        num_ch_zones=1
    ):
        """Initialize."""

        self.device = device
        self._hass = hass
        self.name = name
        self.num_ch_zones = num_ch_zones

        if not sensors:
            sensors = list()
        if not binary_sensors:
            binary_sensors = list()
        if not switches:
            switches = list()
        if not selectors:
            selectors = list()

        list_of_sensors = list({*sensors, *binary_sensors, *switches, *selectors})
        """ Some sensors or switches are not part of API """
        if PARAM_CHANGING_DATA in list_of_sensors:
            list_of_sensors.remove(PARAM_CHANGING_DATA)
        if PARAM_VERSION in list_of_sensors:
            list_of_sensors.remove(PARAM_VERSION)

        self.ariston_api = AristonHandler(
            username=username,
            password=password,
            sensors=list_of_sensors,
            logging_level=logging,
            gw=gw,
            set_max_retries=retries,
            period_get_request=period_get,
            period_set_request=period_set,
            max_zones=num_ch_zones,
        )


class AristonDevice:
    """Representation of a base Ariston discovery device."""

    def __init__(self, api, device):
        """Initialize the entity."""
        self.api = api
        self.device = device

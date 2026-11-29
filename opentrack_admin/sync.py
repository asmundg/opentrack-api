"""Browser-free meet maintenance built on the OpenTrack REST API.

Covers the parts of the workflow a director-level API token can do:

* setting event start times / day / field attempts (``set_event_times``)
* seeding competitor PB data (``update_pbs``)
* drawing track lanes from seeding performances (``draw_lanes``)

Creating competitions, importing athletes and merging events are not available
to a director token (the API rejects the relevant POSTs), so those stay on the
Playwright path.
"""

import csv
import logging
import re
from pathlib import Path

from pblookup.lookup import PBLookupService

from shared.lanes import is_staggered, lane_preference

from .api import OpenTrackAPI, OpenTrackAPIError
from .events import (
    AttemptConfig,
    EventMergeGroup,
    EventSchedule,
    event_code_from_scheduler_name,
    fold_masters_to_senior,
    get_category_age,
    is_horizontal_field_event,
    is_track_event,
    lookup_athlete_pb_sb,
    normalize_category,
)

logger = logging.getLogger(__name__)


def _to_api_event_code(schedule_code: str) -> str:
    """Map an admin discipline code to OpenTrack's API ``event_code``.

    Distances carry an 'm' in the schedule ("400m", "4x60m") but are bare in
    the API ("400", "4x60"); hurdles ("60H") and field codes ("LJ") already
    match.
    """
    m = re.match(r"^(\d+(?:x\d+)?)m$", schedule_code)
    return m.group(1) if m else schedule_code


def _discipline_from_api_code(api_code: str) -> str:
    """Inverse of :func:`_to_api_event_code`: API ``event_code`` to admin code."""
    return f"{api_code}m" if re.match(r"^\d+(?:x\d+)?$", api_code) else api_code


def set_merged_names(
    api: OpenTrackAPI,
    comp_id: str,
    merge_groups: list[EventMergeGroup],
) -> tuple[int, list[tuple[str, str]]]:
    """Set each merged track event's combined name on its primary, via the API.

    Merging itself needs the browser, but the merged event's display name (e.g.
    ``"G/J 11-13 60 meter hekk"``) is just the primary event's ``name`` field, so
    it can be PATCHed over the API. Running this on the API path keeps names in
    sync even when the browser merge phase is skipped (``--no-merge``) or when a
    prior merge left the primary with its single-category name.

    Each group's primary is matched to its OpenTrack event by ``(event_code,
    category)``. Idempotent: a primary already carrying the combined name is left
    untouched. Returns ``(updated, errors)``.
    """
    events = api.get_events(comp_id)
    by_key: dict[tuple[str, str], dict] = {
        (str(e["event_code"]), str(e["category"])): e for e in events
    }

    updated = 0
    errors: list[tuple[str, str]] = []
    for group in merge_groups:
        primary = group.primary
        label = group.merged_name
        key = (_to_api_event_code(primary.event), primary.search_category)
        event = by_key.get(key)
        if event is None:
            errors.append((label, "no matching OpenTrack event"))
            logger.warning("No OpenTrack event for merged group %s (looked up %s)", label, key)
            continue

        if event.get("name") == group.merged_name:
            continue

        try:
            api.patch_event(event, name=group.merged_name)
            updated += 1
            logger.info("Named %s (%s) -> %s", event["event_id"], key, group.merged_name)
        except OpenTrackAPIError as e:
            errors.append((label, str(e)))

    return updated, errors


def set_event_times(
    api: OpenTrackAPI,
    comp_id: str,
    schedules: list[EventSchedule],
    day: int | None = None,
    merge_groups: list[EventMergeGroup] | None = None,
) -> tuple[int, list[tuple[str, str]]]:
    """Set start time (and, for horizontal field events, attempts) per event.

    Matches each schedule row to its OpenTrack event by ``(event_code,
    category)``, then PATCHes ``r1_time`` (and ``day`` when given). Horizontal
    field events also get ``max_field_attempts`` and ``cut_after_round`` from the
    category's :class:`AttemptConfig`.

    Non-primary members of ``merge_groups`` stop existing as separate OpenTrack
    events once merged, and their primary carries the time, so a missing one is
    skipped rather than reported as an error.

    Returns ``(updated, errors)`` where ``errors`` is ``(label, message)``.
    """
    events = api.get_events(comp_id)
    by_key: dict[tuple[str, str], dict] = {
        (str(e["event_code"]), str(e["category"])): e for e in events
    }
    merged_away = {
        (_to_api_event_code(s.event), fold_masters_to_senior(s.category))
        for group in merge_groups or []
        for s in group.others
    }

    updated = 0
    errors: list[tuple[str, str]] = []
    for sched in schedules:
        label = f"{sched.category} {sched.event}"
        if sched.category.upper() == "FIFA":
            continue

        key = (_to_api_event_code(sched.event), fold_masters_to_senior(sched.category))
        event = by_key.get(key)
        if event is None:
            if key in merged_away:
                logger.info("%s already merged into its primary, skipping", label)
                continue
            errors.append((label, "no matching OpenTrack event"))
            logger.warning("No OpenTrack event for %s (looked up %s)", label, key)
            continue

        fields: dict[str, object] = {"r1_time": sched.start_time.strftime("%H:%M")}
        if day is not None:
            fields["day"] = day
        if is_horizontal_field_event(sched.event):
            cfg = AttemptConfig.for_category(sched.category)
            fields["max_field_attempts"] = cfg.attempts
            fields["cut_after_round"] = cfg.field_cut

        try:
            api.patch_event(event, **fields)
            updated += 1
            logger.info("Set %s (%s) -> %s", event["event_id"], label, fields["r1_time"])
        except OpenTrackAPIError as e:
            errors.append((label, str(e)))

    return updated, errors


def update_pbs(
    api: OpenTrackAPI,
    comp_id: str,
    default_club: str = "",
    debug: bool = False,
    event_filter: str | None = None,
    category_filter: str | None = None,
) -> tuple[int, list[tuple[str, str]]]:
    """Seed competitor PB and SB values from the external stats site.

    Competitor-driven: every entered event is read straight from the
    competitors endpoint, so this works before seeding and across merged/renamed
    events. For each event the athlete's all-time personal best (``pb``) and
    current-season best (``sb``) are looked up in a single matched pass.
    Athletes under 13 are skipped. Only competitors whose ``pb``/``sb`` data
    actually changes are PUT back.

    Optional ``event_filter`` (admin discipline code, e.g. ``"LJ"``) and
    ``category_filter`` (e.g. ``"J15"``) restrict the update to a single event.

    Returns ``(competitors_updated, errors)``.
    """
    competitors = api.get_competitors(comp_id)
    service = PBLookupService(debug=debug)

    api_event_filter = _to_api_event_code(event_filter) if event_filter else None
    cat_filter = fold_masters_to_senior(category_filter) if category_filter else None

    updated = 0
    errors: list[tuple[str, str]] = []
    for comp in competitors:
        name = f"{comp.get('first_name', '')} {comp.get('last_name', '')}".strip()
        category = comp.get("category") or ""

        if cat_filter and fold_masters_to_senior(category) != cat_filter:
            continue

        age = get_category_age(category)
        if age is not None and age < 13:
            continue

        club = comp.get("team_name") or default_club
        changed = False
        for entry in comp.get("events_entered", []):
            api_code = str(entry.get("event_code") or "")
            if api_event_filter and api_code != api_event_filter:
                continue

            discipline = _discipline_from_api_code(api_code)
            pb_value, sb_value = lookup_athlete_pb_sb(
                service, name, club, "", discipline, category, debug=debug
            )
            if pb_value is not None and entry.get("pb") != pb_value:
                entry["pb"] = pb_value
                changed = True
            if sb_value is not None and entry.get("sb") != sb_value:
                entry["sb"] = sb_value
                changed = True

        if not changed:
            continue

        try:
            api.put_competitor(comp)
            updated += 1
            logger.info("Updated PBs for %s (%s)", comp.get("competitor_id"), name)
        except OpenTrackAPIError as e:
            errors.append((name, str(e)))

    return updated, errors


def parse_seed_performance(sp: str | None) -> float | None:
    """Parse an OpenTrack seeding performance into seconds.

    Handles ``"11.65"``, ``"1:59.39"`` and ``"1:02:03.4"``, with either a dot or
    a comma as the decimal separator. Returns ``None`` for blank or unparseable
    values so unseeded athletes can be sorted last.
    """
    if not sp:
        return None
    parts = str(sp).strip().replace(",", ".").split(":")
    try:
        values = [float(p) for p in parts]
    except ValueError:
        return None
    seconds = 0.0
    for value in values:
        seconds = seconds * 60 + value
    return seconds


def is_group_start(discipline: str) -> bool:
    """Whether a race starts as a group at the kerb, so everyone runs lane 1.

    Distance races are not run in lanes: the field starts together on the
    waterfall line and cuts in immediately, so every athlete is recorded in
    lane 1. Covers 600m and everything from 1500m up. The 800m is excluded —
    it starts in lanes and breaks after the first bend.
    """
    m = re.match(r"^(\d+)m$", discipline)
    if not m:
        return False
    distance = int(m.group(1))
    return distance == 600 or distance >= 1500


def parse_track_lane_csv(path: Path) -> dict[tuple[str, str], list[int]]:
    """Parse a ``*_track_lanes.csv`` from `scheduler from-events`.

    Returns ``{(api_event_code, categories): [lanes]}``, where ``categories`` is
    one band — athletes sharing the same hurdle setup and start type. Lanes
    within a band are interchangeable; the empty lanes between bands are what
    the plan is protecting, and seeding order knows nothing about them.
    """
    lanes: dict[tuple[str, str], list[int]] = {}
    with path.open(encoding="utf-8") as f:
        for row in csv.DictReader(f):
            code = _to_api_event_code(
                event_code_from_scheduler_name(row["event_type"].strip())
            )
            band = ",".join(
                sorted(normalize_category(c.strip()) for c in row["categories"].split(","))
            )
            lanes.setdefault((code, band), []).append(int(row["lane"]))
    return lanes


def parse_avoid_lane(spec: str) -> tuple[int, int]:
    """Parse ``--avoid-lane`` as ``LANE`` or ``LANE:MIN_AGE`` into ``(lane, min_age)``."""
    lane, _, min_age = spec.partition(":")
    return int(lane), int(min_age or 0)


def parse_lane_order(spec: str) -> list[int]:
    """Parse ``--lane-order`` ("5,6,7,1,2") into lane numbers, best first."""
    return [int(lane) for lane in spec.split(",")]


def lanes_to_avoid(results: list[dict], avoid: dict[int, int]) -> list[int]:
    """The avoided lanes that apply to a heat, least avoided first.

    ``avoid`` maps a lane to the age from which it is avoided. The heat's
    oldest athlete decides, judged by each athlete's own age class; senior
    classes count as older than any threshold. A lane avoided from a lower age
    is avoided more widely, so it comes last and is used last.
    """
    ages = [get_category_age(r.get("category") or "") for r in results]
    oldest = max((age if age is not None else 999 for age in ages), default=0)
    applies = [lane for lane, min_age in avoid.items() if oldest >= min_age]
    return sorted(applies, key=lambda lane: -avoid[lane])


def draw_lanes(
    api: OpenTrackAPI,
    comp_id: str,
    track_lanes: dict[tuple[str, str], list[int]] | None = None,
    avoid_lanes: dict[int, int] | None = None,
    lane_order: list[int] | None = None,
) -> tuple[int, list[tuple[str, str]]]:
    """Assign track lanes by seeding performance.

    OpenTrack only seeds by performance when it splits entries into several
    heats; a single heat keeps whatever order the start-list fetch produced. So
    read each track heat's start list, order it by the ``sp`` value that
    ``update_pbs`` populated (athletes without one go to the least favoured
    lanes), and write the lanes back. See :func:`lane_preference` for the order.

    ``track_lanes`` (from :func:`parse_track_lane_csv`) constrains the heats it
    covers to the planned lanes, so hurdle setups and block starts keep their
    gutter lanes. Seeding still decides who gets which lane within a band.

    ``avoid_lanes`` maps a lane to the age from which it is drawn last (see
    :func:`lanes_to_avoid`).
    ``lane_order`` replaces the straight-race order (see :func:`lane_preference`).

    Returns ``(units_updated, errors)`` where ``errors`` is ``(label, message)``.
    """
    updated = 0
    errors: list[tuple[str, str]] = []
    categories = _competitor_categories(api, comp_id) if track_lanes else {}
    for event in api.get_events(comp_id):
        code = str(event["event_code"])
        discipline = _discipline_from_api_code(code)
        if not is_track_event(discipline):
            continue

        group_start = is_group_start(discipline)
        lanes = lane_preference(
            int(event.get("lanes") or 8), staggered=is_staggered(discipline)
        )
        for unit_ref in event.get("units") or []:
            label = f"{event.get('name') or code} {unit_ref.get('heat_name', '')}".strip()
            try:
                unit = api.get_unit(unit_ref["url"])
                results = unit.get("results") or []
                if not results:
                    continue

                planned = _planned_lanes(track_lanes, code, results, categories, lanes)
                if group_start:
                    # A waterfall start has no lanes to run out of, so the
                    # heat size is not capped by the track.
                    ordered = _by_seed_time(results)
                    for row in ordered:
                        row["lane"] = 1
                elif planned is not None:
                    ordered = planned
                else:
                    if len(results) > len(lanes):
                        errors.append((label, f"{len(results)} athletes for {len(lanes)} lanes"))
                        continue
                    heat_lanes = lane_preference(
                        int(event.get("lanes") or 8),
                        staggered=is_staggered(discipline),
                        avoid=lanes_to_avoid(results, avoid_lanes or {}),
                        order=lane_order or (),
                    )
                    ordered = _by_seed_time(results)
                    for lane, row in zip(heat_lanes, ordered):
                        row["lane"] = lane

                api.patch_unit(unit_ref["url"], results=results)
                updated += 1
                logger.info(
                    "Lanes drawn for %s: %s",
                    label,
                    ", ".join(f"{r['lane']}={r.get('bib')}" for r in ordered),
                )
            except OpenTrackAPIError as e:
                errors.append((label, str(e)))

    return updated, errors


def _by_seed_time(results: list[dict]) -> list[dict]:
    """Results fastest first; missing seed times sort last, then by bib."""
    return sorted(
        results,
        key=lambda r: (
            parse_seed_performance(r.get("sp")) is None,
            parse_seed_performance(r.get("sp")) or 0.0,
            str(r.get("bib") or ""),
        ),
    )


def _competitor_categories(api: OpenTrackAPI, comp_id: str) -> dict[str, str]:
    """Map bib -> normalized category for every competitor."""
    return {
        str(c["competitor_id"]): normalize_category(str(c.get("category") or ""))
        for c in api.get_competitors(comp_id)
    }


def _planned_lanes(
    track_lanes: dict[tuple[str, str], list[int]] | None,
    code: str,
    results: list[dict],
    categories: dict[str, str],
    preference: list[int],
) -> list[dict] | None:
    """Apply the planned lanes to `results`, or None if this heat has no plan.

    Raises when the plan and the start list disagree on who is in the heat:
    falling back to a seeded draw would drop the gutter lanes that keep hurdle
    setups and block starts apart.
    """
    if not track_lanes:
        return None
    bands = {
        (event, category): band
        for event, band in track_lanes
        for category in band.split(",")
    }
    # Several heats share one event code, so the heat this plan applies to is the
    # one whose athletes it names. A heat it says nothing about keeps the draw.
    categories_present = {categories.get(str(r.get("bib")), "") for r in results}
    if not any((code, category) in bands for category in categories_present):
        return None

    by_band: dict[str, list[dict]] = {}
    for row in results:
        category = categories.get(str(row.get("bib")), "")
        band = bands.get((code, category))
        if band is None:
            raise OpenTrackAPIError(
                f"{category or 'an athlete'} is in the start list but not in the "
                "lane plan — regenerate it with `scheduler from-events`"
            )
        by_band.setdefault(band, []).append(row)

    ordered: list[dict] = []
    for band, rows in by_band.items():
        planned = track_lanes[(code, band)]
        if len(planned) != len(rows):
            raise OpenTrackAPIError(
                f"lane plan has {len(planned)} lane(s) for {band} but the start "
                f"list has {len(rows)} athlete(s) — regenerate the plan with "
                "`scheduler from-events`"
            )
        # Best lane in the band goes to the fastest.
        by_preference = sorted(
            planned, key=lambda l: preference.index(l) if l in preference else len(preference)
        )
        for lane, row in zip(by_preference, _by_seed_time(rows)):
            row["lane"] = lane
        ordered.extend(rows)
    return sorted(ordered, key=lambda r: r["lane"])

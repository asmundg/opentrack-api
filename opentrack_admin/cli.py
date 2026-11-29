"""Command-line interface for OpenTrack automation."""

import logging
import sys
from datetime import date
from pathlib import Path
from typing import Annotated, Optional

import typer

from .api import OpenTrackAPI
from .browser import OpenTrackSession
from .competition import CompetitionCreator, CompetitionDetails
from .config import OpenTrackConfig
from .events import EventSchedule, EventScheduler, parse_schedule_csv, parse_schedule_file, parse_event_schedule_csv, parse_event_merge_groups, Checkpoint, THROWING_EVENTS
from . import sync
from pblookup import PBLookupService

# Create the typer app for admin commands
app = typer.Typer(
    name="admin",
    help="OpenTrack event administration automation",
    no_args_is_help=True,
)


def setup_logging(verbose: bool = False) -> None:
    """Configure logging based on verbosity."""
    level = logging.DEBUG if verbose else logging.INFO
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )


@app.command("test-login")
def test_login() -> None:
    """Test login to OpenTrack."""
    config = OpenTrackConfig.from_env()
    
    if not config.username or not config.password:
        print("❌ Error: OPENTRACK_USERNAME and OPENTRACK_PASSWORD must be set")
        print()
        print("Create a .env file with:")
        print("  OPENTRACK_USERNAME=your_username")
        print("  OPENTRACK_PASSWORD=your_password")
        raise typer.Exit(1)

    print(f"🔐 Testing login to {config.base_url}...")
    
    with OpenTrackSession(config) as session:
        session.goto_home()
        session.login()
        
        if session.is_logged_in():
            print("✅ Login successful!")
        else:
            print("❌ Login failed - check credentials")
            raise typer.Exit(1)


@app.command()
def create(
    name: Annotated[str, typer.Argument(help="Full competition name (e.g., 'Seriestevne 9-2025')")],
    slug: Annotated[str, typer.Argument(help="URL slug (e.g., 'ser9-25')")],
    start_date: Annotated[str, typer.Argument(help="Start date (YYYY-MM-DD)", metavar="DATE")],
    contact_email: Annotated[str, typer.Argument(help="Contact email for the competition")],
    organiser: Annotated[str, typer.Argument(help="Organiser search term (e.g., 'BULTF')")],
    end_date: Annotated[Optional[str], typer.Option("--end-date", help="End date if multi-day (YYYY-MM-DD)")] = None,
    short_name: Annotated[Optional[str], typer.Option("--short-name", help="Short name (optional)")] = None,
    competition_type: Annotated[str, typer.Option("--type", help="Competition type (track, indoor, road, cross_country, trail)")] = "track",
    venue: Annotated[Optional[str], typer.Option("--venue", help="Venue search term (e.g., 'Valhall'); required for track and indoor")] = None,
    website: Annotated[Optional[str], typer.Option("--website", help="Competition/club website URL")] = None,
    entry_link: Annotated[Optional[str], typer.Option("--entry-link", help="External entry link (e.g., Isonen URL)")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose/debug logging")] = False,
) -> None:
    """Create a new competition."""
    setup_logging(verbose=verbose)

    config = OpenTrackConfig.from_env()
    
    if not config.username or not config.password:
        print("❌ Error: OPENTRACK_USERNAME and OPENTRACK_PASSWORD must be set")
        raise typer.Exit(1)

    # Parse date
    try:
        parsed_start_date = date.fromisoformat(start_date)
    except ValueError:
        print(f"❌ Invalid date format: {start_date}")
        print("   Use YYYY-MM-DD format")
        raise typer.Exit(1)

    parsed_end_date = None
    if end_date:
        try:
            parsed_end_date = date.fromisoformat(end_date)
        except ValueError:
            print(f"❌ Invalid end date format: {end_date}")
            raise typer.Exit(1)

    details = CompetitionDetails(
        name=name,
        slug=slug,
        start_date=parsed_start_date,
        end_date=parsed_end_date,
        contact_email=contact_email,
        organiser_search=organiser,
        short_name=short_name or "",
        competition_type=competition_type,
        venue_search=venue or "",
        website=website or "",
        external_entry_link=entry_link or "",
        combined_events_table="tyrving",
    )

    print(f"🏃 Creating competition: {details.name}")
    print(f"   Slug: {details.slug}")
    print(f"   Date: {details.start_date}")
    print(f"   Type: {details.competition_type}")
    print(f"   Venue: {details.venue_search}")
    print(f"   Organiser: {details.organiser_search}")
    print()
    
    with OpenTrackSession(config) as session:
        session.goto_home()
        creator = CompetitionCreator(session)
        
        try:
            url = creator.create_competition(details)
            print(f"✅ Competition created: {url}")
        except Exception as e:
            print(f"❌ Error creating competition: {e}")
            raise typer.Exit(1)


@app.command("import-athletes")
def import_athletes(
    competition_url: Annotated[str, typer.Argument(help="URL of the competition")],
    file: Annotated[Path, typer.Argument(help="XLSX file with athlete data to import")],
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose/debug logging")] = False,
) -> None:
    """Import athletes from XLSX and number competitors."""
    setup_logging(verbose=verbose)

    config = OpenTrackConfig.from_env()

    if not config.username or not config.password:
        print("❌ Error: OPENTRACK_USERNAME and OPENTRACK_PASSWORD must be set")
        raise typer.Exit(1)

    if not file.exists():
        print(f"❌ File not found: {file}")
        raise typer.Exit(1)

    if file.suffix.lower() != ".xlsx":
        print(f"❌ Expected .xlsx file, got: {file.suffix}")
        raise typer.Exit(1)

    print(f"🏃 Importing athletes for: {competition_url}")
    print(f"   File: {file}")
    print()

    with OpenTrackSession(config) as session:
        session.goto_home()
        if not session.is_logged_in():
            session.login()

        session.page.goto(competition_url)

        creator = CompetitionCreator(session)

        try:
            creator.import_athletes(file)
            creator.prepare_athletes()
            print("✅ Athletes imported and numbered")
        except Exception as e:
            print(f"❌ Error: {e}")
            raise typer.Exit(1)


@app.command()
def schedule(
    competition_url: Annotated[str, typer.Argument(help="URL of the competition (e.g., https://norway.opentrack.run/x/2025/NOR/ser9-25/)")],
    file: Annotated[Path, typer.Argument(help="Schedule CSV: either schedule_events.csv (event overview) or Isonen-format schedule.csv")],
    day: Annotated[Optional[int], typer.Option("--day", help="Day number for multi-day meets (1-based)")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose/debug logging")] = False,
    no_checkpoint: Annotated[bool, typer.Option("--no-checkpoint", help="Disable checkpoint (re-process all events even if previously done)")] = False,
    no_merge: Annotated[bool, typer.Option("--no-merge", help="Don't merge track events that share a start time; schedule them as separate heats")] = False,
) -> None:
    """Schedule events (set start times) for a competition.

    Start times and field attempts are set through the OpenTrack API (no
    browser). Merging track groups is not available via the API, so when the
    schedule has merges they are applied with Playwright as a second phase.
    """
    setup_logging(verbose=verbose)

    config = OpenTrackConfig.from_env()

    if not config.username or not config.password:
        print("❌ Error: OPENTRACK_USERNAME and OPENTRACK_PASSWORD must be set")
        raise typer.Exit(1)

    if not file.exists():
        print(f"❌ Schedule file not found: {file}")
        raise typer.Exit(1)
    
    # Detect format: event overview CSV has "event_type" header, Isonen has "Klasse"
    header = file.read_text().split("\n", 1)[0]
    is_event_overview = "event_type" in header
    if is_event_overview:
        schedules = parse_event_schedule_csv(file)
    else:
        schedules = parse_schedule_csv(file.read_text())

    # Track events sharing a start time (a multi-category row in the event
    # overview) run as one heat, expressed in OpenTrack by merging them. The
    # groups also carry the merged display name, which is applied over the API
    # regardless of --no-merge so names stay in sync.
    merge_groups = parse_event_merge_groups(file) if is_event_overview else []

    if not schedules:
        print("❌ No valid events found in schedule file.")
        raise typer.Exit(1)

    print(f"📅 Scheduling {len(schedules)} events...")
    for s in schedules:
        print(f"   {s.category} {s.event} @ {s.start_time.strftime('%H:%M')}")
    print()

    if merge_groups and not no_merge:
        print(f"🔀 {len(merge_groups)} track group(s) will be merged:")
        for g in merge_groups:
            members = " + ".join(s.search_term for s in g.members)
            print(f"   {members} @ {g.primary.start_time.strftime('%H:%M')}")
        print()

    # API phase: set start times (and field attempts) without a browser.
    try:
        api = OpenTrackAPI.from_credentials(
            competition_url, config.username, config.password
        )
        comp_id = api.resolve_competition_id(competition_url)
    except Exception as e:
        print(f"❌ {e}")
        raise typer.Exit(1)

    updated, errors = sync.set_event_times(
        api, comp_id, schedules, day=day, merge_groups=merge_groups
    )
    print(f"✅ Set times for {updated}/{len(schedules)} event(s) via API")
    if errors:
        print()
        print(f"⚠️  {len(errors)} event(s) could not be set:")
        for label, error in errors:
            print(f"   - {label}: {error}")
        raise typer.Exit(1)

    # Browser phase: merging is not available via the API, so drive it with
    # Playwright when track groups need to be merged. The merge form applies
    # the combined name itself; the API pass below covers the --no-merge case
    # and any primary left with its single-category name.
    if not no_merge and merge_groups:
        checkpoint_name = (
            competition_url.rstrip("/").split("/")[-1] if not no_checkpoint else None
        )
        print()
        print(f"🔀 Merging {len(merge_groups)} track group(s) via browser...")
        if checkpoint_name:
            print(f"📍 Using checkpoint: {checkpoint_name}")

        with OpenTrackSession(config) as session:
            session.goto_home()
            if not session.is_logged_in():
                session.login()

            session.page.goto(competition_url)
            scheduler = EventScheduler(session)

            try:
                scheduler.merge_event_groups(merge_groups, checkpoint_name=checkpoint_name)
                print(f"✅ Merged {len(merge_groups)} track group(s)!")
            except Exception as e:
                print()
                print(f"❌ Merge failed: {e}")
                raise typer.Exit(1)

    # Apply merged event names over the API (the combined name is just the
    # primary's name field).
    if merge_groups:
        named, name_errors = sync.set_merged_names(api, comp_id, merge_groups)
        if named:
            print(f"✅ Named {named} merged event(s) via API")
        if name_errors:
            print()
            print(f"⚠️  {len(name_errors)} merged name(s) could not be set:")
            for label, error in name_errors:
                print(f"   - {label}: {error}")


@app.command()
def seed(
    competition_url: Annotated[str, typer.Argument(help="URL of the competition")],
    file: Annotated[Optional[Path], typer.Argument(help="schedule_events.csv; re-asserts merged track names after the draw")] = None,
    track: Annotated[bool, typer.Option("--track/--no-track", help="Seed track start lists")] = True,
    field: Annotated[bool, typer.Option("--field/--no-field", help="Seed field start lists")] = True,
    lanes: Annotated[bool, typer.Option("--lanes/--no-lanes", help="Draw track lanes by seed time")] = True,
    track_lanes: Annotated[Optional[Path], typer.Option("--track-lanes", help="*_track_lanes.csv from `scheduler from-events`; keeps the gutter lanes hurdle setups and block starts need")] = None,
    avoid_lane: Annotated[Optional[list[str]], typer.Option("--avoid-lane", help="LANE or LANE:MIN_AGE: draw the lane last in heats with an athlete of that age or older (Tromsøhallen: 4:12 and 3:15). Repeatable.")] = None,
    lane_order: Annotated[Optional[str], typer.Option("--lane-order", help="Straight-race lane order, best first, e.g. 5,6,7,1,2,3,4,8 (Tromsøhallen)")] = None,
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose/debug logging")] = False,
) -> None:
    """Fetch start lists in random order, then draw track lanes by seed time.

    Run this after `schedule`: merging track heats rebuilds them from the
    combined categories, which discards any start list seeded beforehand. Run
    `update-pbs` first so the lane draw has seeding performances to sort on.

    Pass the event CSV to re-assert merged track names as the final step, so a
    heat cannot go to print calling itself "J12 60 meter" while G13 and G14 run
    in it.
    """
    setup_logging(verbose=verbose)

    config = OpenTrackConfig.from_env()

    if not config.username or not config.password:
        print("❌ Error: OPENTRACK_USERNAME and OPENTRACK_PASSWORD must be set")
        raise typer.Exit(1)

    if not track and not field:
        print("❌ Nothing to seed: --no-track and --no-field are mutually exclusive")
        raise typer.Exit(1)

    if track_lanes and not track_lanes.exists():
        print(f"❌ File not found: {track_lanes}")
        raise typer.Exit(1)
    lane_plan = sync.parse_track_lane_csv(track_lanes) if track_lanes else None

    if file and not file.exists():
        print(f"❌ File not found: {file}")
        raise typer.Exit(1)
    merge_groups = parse_event_merge_groups(file) if file else []

    wanted = ", ".join(n for n, on in (("track", track), ("field", field)) if on)
    print(f"🎲 Seeding {wanted} start lists for: {competition_url}")
    print()

    with OpenTrackSession(config) as session:
        session.goto_home()
        if not session.is_logged_in():
            session.login()

        session.page.goto(competition_url)

        try:
            CompetitionCreator(session).seed_start_lists(track=track, field=field)
            print(f"✅ Seeded {wanted} start lists")
        except Exception as e:
            print(f"❌ Error: {e}")
            raise typer.Exit(1)

    drawing = track and lanes
    if not drawing and not merge_groups:
        return

    try:
        api = OpenTrackAPI.from_credentials(
            competition_url, config.username, config.password
        )
        comp_id = api.resolve_competition_id(competition_url)
    except Exception as e:
        print(f"❌ {e}")
        raise typer.Exit(1)

    lane_errors: list[tuple[str, str]] = []
    if drawing:
        drawn, lane_errors = sync.draw_lanes(api, comp_id, lane_plan, dict(sync.parse_avoid_lane(a) for a in avoid_lane or ()), sync.parse_lane_order(lane_order) if lane_order else None)
        print(f"✅ Drew lanes by seed time for {drawn} heat(s)")

    # Re-seeding rebuilds the heats, so re-assert the combined names last:
    # a merged heat still carrying its primary's single-category name misnames
    # every athlete merged into it on the start list.
    if merge_groups:
        named, name_errors = sync.set_merged_names(api, comp_id, merge_groups)
        print(f"✅ Re-asserted {named} merged track name(s)")
        lane_errors += name_errors

    if lane_errors:
        print()
        print(f"⚠️  {len(lane_errors)} problem(s):")
        for label, error in lane_errors:
            print(f"   - {label}: {error}")
        raise typer.Exit(1)

    _warn_implements_cleared(api, comp_id, competition_url)


def _warn_implements_cleared(api, comp_id: str, competition_url: str) -> None:
    """Warn that seeding wiped the per-athlete implement weights.

    Seeding rebuilds each pool, which clears the weights `set-implements` typed
    in. They are browser-only, so nothing here can read them back to check —
    the only safe assumption after a seed is that they are gone.
    """
    throws = sorted(
        {
            str(e["event_code"])
            for e in api.get_events(comp_id)
            if str(e["event_code"]) in THROWING_EVENTS
        }
    )
    if not throws:
        return
    print()
    print(f"⚠️  Seeding cleared the implement weights for {', '.join(throws)}.")
    print("   Re-run set-implements before generating field cards:")
    print(f"   opentrack admin set-implements {competition_url} <schedule_events.csv> --no-checkpoint")


@app.command("update-pbs")
def update_pbs(
    competition_url: Annotated[str, typer.Argument(help="URL of the competition (e.g., https://norway.opentrack.run/x/2025/NOR/ser9-25/)")],
    file: Annotated[Optional[Path], typer.Argument(help="Ignored (kept for backwards compatibility)")] = None,
    event: Annotated[Optional[str], typer.Option("--event", "-e", help="Single event code (e.g., 'LJ', 'SP', '100m')")] = None,
    category: Annotated[Optional[str], typer.Option("--category", "-c", help="Single event category (e.g., 'G14', 'J15')")] = None,
    club: Annotated[str, typer.Option("--club", help="Default club name for PB lookups (e.g., 'Tyrving')")] = "",
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose/debug logging")] = False,
    debug_pblookup: Annotated[bool, typer.Option("--debug-pblookup", help="Enable debug output from pblookup service")] = False,
) -> None:
    """Update PB and SB values for competitors via the OpenTrack API.

    Competitor-driven: reads every entered event straight from the competitors
    endpoint and sets each athlete's all-time PB and current-season SB, so it
    works before seeding and across merged/renamed events. Use --event and
    --category to restrict to a single event. No browser is launched. OpenTrack
    only allows competitor edits within 7 days of the competition finish date.
    """
    setup_logging(verbose=verbose)

    config = OpenTrackConfig.from_env()

    if not config.username or not config.password:
        print("❌ Error: OPENTRACK_USERNAME and OPENTRACK_PASSWORD must be set")
        raise typer.Exit(1)

    single_event_mode = bool(event and category)
    if single_event_mode:
        print(f"📊 Updating PB/SB for single event: {category} {event}")
    else:
        print("📊 Updating PB/SB for all entered events (competitor-driven)...")
    if club:
        print(f"   Default club: {club}")
    print()

    try:
        api = OpenTrackAPI.from_credentials(
            competition_url, config.username, config.password
        )
        comp_id = api.resolve_competition_id(competition_url)
    except Exception as e:
        print(f"❌ {e}")
        raise typer.Exit(1)

    total_updated, errors = sync.update_pbs(
        api,
        comp_id,
        default_club=club,
        debug=debug_pblookup,
        event_filter=event if single_event_mode else None,
        category_filter=category if single_event_mode else None,
    )

    print()
    print(f"✅ Updated PB/SB for {total_updated} competitor(s)")
    if errors:
        print()
        print(f"⚠️  {len(errors)} competitor(s) failed to update:")
        for who, error in errors:
            print(f"   - {who}: {error}")
        raise typer.Exit(1)


@app.command("set-implements")
def set_implements(
    competition_url: Annotated[str, typer.Argument(help="URL of the competition (e.g., https://norway.opentrack.run/x/2025/NOR/ser9-25/)")],
    file: Annotated[Path, typer.Argument(help="Schedule file: schedule_events.csv (event overview), Isonen-format schedule.csv, or Isonen-format .xlsx")],
    verbose: Annotated[bool, typer.Option("--verbose", "-v", help="Enable verbose/debug logging")] = False,
    no_checkpoint: Annotated[bool, typer.Option("--no-checkpoint", help="Disable checkpoint (re-process all events even if previously done)")] = False,
) -> None:
    """Set implement weights for throwing events (SP, DT, JT, HT).

    Pool seeding must already be done (run `update-pbs` first), otherwise
    the per-pool weight editor will be empty and the command will fail.
    """
    setup_logging(verbose=verbose)
    logger = logging.getLogger(__name__)

    config = OpenTrackConfig.from_env()

    if not config.username or not config.password:
        print("❌ Error: OPENTRACK_USERNAME and OPENTRACK_PASSWORD must be set")
        raise typer.Exit(1)

    if not file.exists():
        print(f"❌ Schedule file not found: {file}")
        raise typer.Exit(1)

    schedules = parse_schedule_file(file)

    if not schedules:
        print("❌ No valid events found in schedule file.")
        raise typer.Exit(1)

    # Build worklist: skip FIFA (unknown to OpenTrack) and anything that
    # isn't a throw. The schedule's implement_weight is only used as a
    # display hint and as a filter for events where no category in the
    # schedule has a weight (e.g. rekrutt/G10 DT). set_implement_weights
    # resolves the weight from the event category, and per-row for masters.
    worklist: list[tuple[EventSchedule, str]] = []
    skipped_no_weight: list[EventSchedule] = []
    for sched in schedules:
        if sched.category.upper() == "FIFA":
            continue
        if not sched.is_throwing_event:
            continue
        weight = sched.implement_weight
        if weight is None:
            skipped_no_weight.append(sched)
            continue
        worklist.append((sched, weight))

    if skipped_no_weight:
        print(f"⚠️  Skipping {len(skipped_no_weight)} throwing event(s) with no weight in table (set manually):")
        for sched in skipped_no_weight:
            print(f"   {sched.search_term}")
        print()

    if not worklist:
        print("❌ No throwing events with implement weights found in schedule.")
        raise typer.Exit(1)

    print(f"⚖️  Setting implement weights for {len(worklist)} event(s) (per-athlete):")
    for sched, weight in worklist:
        print(f"   {sched.search_term} (schedule category → {weight})")
    print()

    # Use a separate checkpoint name to avoid colliding with schedule/PB
    # checkpoints.
    checkpoint_name = None
    if not no_checkpoint:
        slug = competition_url.rstrip("/").split("/")[-1]
        checkpoint_name = f"{slug}-implements"
        print(f"📍 Using checkpoint: {checkpoint_name}")

    checkpoint = Checkpoint(checkpoint_name) if checkpoint_name else None

    def ckpt_key(sched: EventSchedule) -> str:
        return f"{sched.search_term}|event={sched.event}"

    if checkpoint:
        skip_count = sum(1 for sched, _ in worklist if checkpoint.is_done(ckpt_key(sched)))
        if skip_count > 0:
            print(f"   Skipping {skip_count} already-completed events")

    with OpenTrackSession(config) as session:
        session.goto_home()
        if not session.is_logged_in():
            session.login()

        session.page.goto(competition_url)

        scheduler = EventScheduler(session)
        scheduler.navigate_to_events_table()

        processed = 0
        errors: list[tuple[str, str]] = []

        for i, (sched, weight) in enumerate(worklist, 1):
            key = ckpt_key(sched)
            if checkpoint and checkpoint.is_done(key):
                print(f"⏭️  Skipping {i}/{len(worklist)}: {sched.search_term} (already done)")
                continue

            print(f"⚖️  Processing {i}/{len(worklist)}: {sched.search_term} (per-athlete; schedule hint {weight})")

            try:
                scheduler.find_and_click_event(sched)
                scheduler.set_implement_weights(sched.event, sched.search_category)
                processed += 1

                if checkpoint:
                    checkpoint.mark_done(key)

                scheduler.navigate_to_events_table()

            except Exception as e:
                logger.error(f"Error processing {sched.search_term}: {e}")
                errors.append((sched.search_term, str(e)))
                # Hard reset on failure: the weight editor leaves the page
                # in an unknown state (dirty Handsontable, partial save).
                # Re-anchor on the competition URL before retrying nav.
                try:
                    session.page.goto(competition_url, wait_until="load")
                    scheduler.navigate_to_events_table()
                except Exception:
                    pass

        print()
        print(f"✅ Set implement weights for {processed} event(s)")

        if errors:
            print()
            print(f"⚠️  {len(errors)} events had errors:")
            for event, error in errors:
                print(f"   - {event}: {error}")
            raise typer.Exit(1)


@app.command("lookup-pb")
def lookup_pb(
    name: Annotated[str, typer.Argument(help="Athlete's full name")],
    club: Annotated[str, typer.Option("--club", "-c", help="Club name for disambiguation")] = "",
    birth_date: Annotated[str, typer.Option("--birth", "-b", help="Birth date (DD.MM.YYYY) for disambiguation")] = "",
    debug: Annotated[bool, typer.Option("--debug", "-d", help="Enable debug output")] = False,
) -> None:
    """Look up PBs for an athlete by name."""
    service = PBLookupService(debug=debug)

    print(f"🔍 Looking up: {name}")
    if club:
        print(f"   Club: {club}")
    if birth_date:
        print(f"   Birth: {birth_date}")
    print()

    athlete = service.lookup_athlete(name, club=club, birth_date=birth_date)

    if not athlete:
        print("❌ No athlete found")
        raise typer.Exit(1)

    print(f"✅ Found: {athlete.name}")
    if athlete.birth_date:
        print(f"   Birth: {athlete.birth_date}")
    if athlete.clubs:
        print(f"   Clubs: {', '.join(athlete.clubs)}")
    print()

    if athlete.outdoor_pbs:
        print("Outdoor PBs:")
        for event, result in sorted(athlete.outdoor_pbs.items()):
            print(f"   {event}: {result}")

    if athlete.indoor_pbs:
        print("\nIndoor PBs:")
        for event, result in sorted(athlete.indoor_pbs.items()):
            print(f"   {event}: {result}")

    if not athlete.outdoor_pbs and not athlete.indoor_pbs:
        print("   No PBs found")


# Legacy entry point for backwards compatibility
def main() -> int:
    """Legacy entry point - redirects to typer app."""
    app()
    return 0


if __name__ == "__main__":
    app()

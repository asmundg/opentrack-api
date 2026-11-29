import json
import re
from datetime import date, timedelta
from pathlib import Path
from typing import Any


def _fetch_with_browser(url: str) -> dict[str, Any]:
    """Fetch JSON data using Playwright to bypass Cloudflare challenges."""
    from playwright.sync_api import sync_playwright

    print("Direct fetch blocked, fetching via browser...")
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False, channel="chrome")
        page = browser.new_page()
        page.goto(url, wait_until="domcontentloaded")
        page.wait_for_function(
            """() => {
                try { JSON.parse(document.body.innerText); return true; }
                catch { return false; }
            }""",
            timeout=30000,
        )
        text = page.inner_text("body")
        browser.close()
    return json.loads(text)


def fetch_json_data(url: str) -> dict[str, Any]:
    """Fetch JSON data from a given URL, falling back to browser if blocked."""
    import urllib.error
    import urllib.request

    if not url.endswith("/json/"):
        if url.endswith("/"):
            url += "json/"
        else:
            url += "/json/"

    print(f"Fetching data from {url}")
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36"
            },
        )
        with urllib.request.urlopen(req) as response:
            return json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        if e.code == 403:
            return _fetch_with_browser(url)
        raise


def process_local_json(filepath: str) -> dict[str, Any]:
    """Process a local JSON file instead of fetching from URL."""
    try:
        with open(filepath, "r", encoding="utf-8") as f:
            data = json.load(f)
            return data
    except FileNotFoundError:
        raise FileNotFoundError(f"File not found: {filepath}")
    except json.JSONDecodeError as e:
        raise json.JSONDecodeError(
            f"JSON Decode Error in {filepath}: {e.msg}", e.doc, e.pos
        )


def get_meeting_name(json_data: dict[str, Any]) -> str:
    """Extract meeting name from OpenTrack JSON data."""
    return json_data["fullName"]


def create_safe_filename(meeting_name: str) -> str:
    """Create a safe filename from the meeting name."""
    safe_name = re.sub(r"[^\w\s-]", "", meeting_name)
    safe_name = re.sub(r"[\s-]+", "_", safe_name)
    return safe_name


def clean_event_name(event_name: str) -> str:
    """Clean event name by removing category prefix if present."""
    # Strip category prefix from event name if present
    # For example, convert "G16 200 meter" to just "200 meter"
    event_name_parts = event_name.split(" ", 1)
    clean_name = event_name

    # Common Norwegian category prefixes: G (Gutter/Boys), J (Jenter/Girls),
    # K (Kvinner/Women), M (Menn/Men), followed by age group
    if len(event_name_parts) > 1:
        first_part = event_name_parts[0]
        # Check if first part starts with a category letter and contains numbers (age)
        if first_part.startswith(("G", "J", "K", "M")) and any(
            char.isdigit() for char in first_part
        ):
            clean_name = event_name_parts[1]

    return clean_name


# Define all known event codes centrally
TRACK_EVENT_CODES = [
    "60",
    "100",
    "150",
    "200",
    "300",
    "400",
    "600",
    "800",
    "1500",
    "3000",
    "5000",
    "10000",
    "60H",
    "80H",
    "100H",
    "110H",
    "200H",
    "300H",
    "400H",
    "3000SC",
    "4x100",
    "4x162",
    "4x200",
    "4x324",
    "4x400",
]

FIELD_EVENT_CODES = ["LJ", "TJ", "HJ", "DT", "JT", "SP", "HT", "PV", "BT"]

# Union of all known event codes
ALL_KNOWN_EVENT_CODES = TRACK_EVENT_CODES + FIELD_EVENT_CODES


def get_track_event_codes() -> list[str]:
    """Get list of all known track event codes."""
    return TRACK_EVENT_CODES.copy()


def get_field_event_codes() -> list[str]:
    """Get list of all known field event codes."""
    return FIELD_EVENT_CODES.copy()


def get_all_event_codes() -> list[str]:
    """Get list of all known event codes (track + field)."""
    return ALL_KNOWN_EVENT_CODES.copy()


def is_track_event(event_code: str) -> bool:
    """Check if an event code represents a track event."""
    return any(code in event_code for code in TRACK_EVENT_CODES)


def is_field_event(event_code: str) -> bool:
    """Check if an event code represents a field event."""
    return any(code in event_code for code in FIELD_EVENT_CODES)


def validate_events(
    data: dict[str, Any], strict_mode: bool = True
) -> list[dict[str, Any]]:
    """
    Validate that all events in the data are recognized.

    Args:
        data: JSON dictionary of competitor data from OpenTrack
        strict_mode: If True, raises exception for unrecognized events.
                    If False, just logs warnings and returns list of unrecognized events.

    Returns:
        List of unrecognized events (empty if all events are recognized)

    Raises:
        ValueError: If strict_mode is True and unrecognized events are found
    """
    if "events" not in data:
        if strict_mode:
            raise ValueError(
                "Data must be a dict with 'events' key from OpenTrack JSON"
            )
        return []

    unrecognized_events = []

    for event in data["events"]:
        event_code = event.get("eventCode", "")
        event_id = event.get("eventId", "unknown")
        event_name = event.get("name", "Unknown Event")

        # Check if this event matches any known event code
        is_recognized = any(code in event_code for code in ALL_KNOWN_EVENT_CODES)

        if not is_recognized:
            unrecognized_events.append(
                {
                    "eventCode": event_code,
                    "eventId": event_id,
                    "name": event_name,
                    "full_event": event,
                }
            )

    if unrecognized_events:
        error_details = []
        for event in unrecognized_events:
            error_details.append(
                f"  - {event['name']} (Code: '{event['eventCode']}', ID: {event['eventId']})"
            )

        error_message = (
            f"Found {len(unrecognized_events)} unrecognized event(s):\n"
            + "\n".join(error_details)
        )
        error_message += f"\n\nKnown track events: {', '.join(TRACK_EVENT_CODES)}"
        error_message += f"\nKnown field events: {', '.join(FIELD_EVENT_CODES)}"

        if strict_mode:
            raise ValueError(error_message)
        else:
            print(f"WARNING: {error_message}")

    return unrecognized_events


def load_opentrack_data(input_source: str) -> dict[str, Any]:
    """Load OpenTrack data from URL or local file."""
    if input_source.startswith("http://") or input_source.startswith("https://"):
        return fetch_json_data(input_source)
    else:
        return process_local_json(input_source)


def report_date_suffix(meeting_date: str, day: int | None) -> str:
    """Filename suffix naming the printed day: "_YYYY-MM-DD", or "_dayN" without a meet date."""
    if meeting_date:
        printed = date.fromisoformat(meeting_date) + timedelta(days=(day or 1) - 1)
        return f"_{printed.isoformat()}"
    return f"_day{day}" if day is not None else ""


def add_schedule_only_events(data: dict[str, Any], schedule_csv: Path) -> None:
    """Append the schedule's FIFA rows to ``data["events"]`` as events with no entries.

    FIFA is not an OpenTrack class, so those rows never reach the competition.
    Adding them here gives them the same printed pages as every other event,
    with no athletes listed.
    """
    # Imported here: the admin package pulls in Playwright, which the other
    # report helpers do not need.
    from opentrack_admin.events import AttemptConfig, get_event_name, parse_event_schedule_csv
    from opentrack_admin.sync import _to_api_event_code

    for sched in parse_event_schedule_csv(schedule_csv):
        if sched.category.upper() != "FIFA":
            continue
        code = _to_api_event_code(sched.event)
        name = f"FIFA {get_event_name(sched.event)}"
        event_id = f"FIFA-{code}"
        start = sched.start_time.strftime("%H:%M")
        data["events"].append(
            {
                "eventId": event_id,
                "eventCode": code,
                "name": name,
                "category": "FIFA",
                "day": 1,
                "r1Time": start,
                "rounds": "1",
                "lanes": 8,
                "maxFieldAttempts": AttemptConfig.for_category("FIFA").attempts,
                "units": [
                    {
                        "id": event_id,
                        "eventId": event_id,
                        "eventCode": code,
                        "eventName": name,
                        "heat": 1,
                        "heatName": "",
                        "day": 1,
                        "round": 1,
                        "scheduledStartTime": start,
                        "results": [],
                    }
                ],
            }
        )

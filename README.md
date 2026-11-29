# OpenTrack Admin Automation

Automation for administering [OpenTrack](https://norway.opentrack.run) events.

OpenTrack's REST API handles the parts a director-level token is allowed to do:
setting event start times / field attempts (`schedule`) and seeding PB data
(`update-pbs`). Creating competitions, importing athletes and merging events are
not available to a director token, so those run through Playwright browser
automation. Commands target the API host derived from the competition URL, so
pointing them at a `test-*` URL uses the matching [test server](https://docs.opentrack.run/start/testserver/).

## Setup

```bash
# Install dependencies
uv sync

# Browser automation drives your installed Google Chrome (OpenTrack's
# Cloudflare challenge rejects Playwright's bundled Chromium), using a
# dedicated profile under ~/.opentrack-admin/chrome-profile.

# Copy and configure environment
cp .env.example .env
# Edit .env with your OpenTrack credentials
```

### Create Competition

```bash
opentrack admin create "Seriestevne 2" "bultf-ser2-26" 2026-02-23 bultromsofriidrett@gmail.com BULTF --venue Valhall --website https://bul-tromso.no/bul-troms%C3%B8/friidrett --entry-link https://isonen.no/event/cmjszsar000are3010ml8gvrc/
```

Idempotent: if a competition with the given slug already exists (looked up via
`{base}/x/{year}/NOR/{slug}/`), the create form is skipped and configuration
resumes from where it left off. Re-run the same command after a mid-flow
failure and it picks up from where it stopped.

```bash
opentrack admin import-athletes <opentrack url> <isonen xlsx>
```

### Schedule

Pull the participant list straight from iSonen instead of downloading it by
hand. Login goes through Idrettens ID and can't be scripted, so the command
borrows the session from a Chrome you are already logged in to:

```bash
/Applications/Google\ Chrome.app/Contents/MacOS/Google\ Chrome \
    --remote-debugging-port=9222 --user-data-dir=~/Library/Application\ Support/ChromeCDP

opentrack scheduler fetch-participants https://isonen.no/event/<event-id>/ -o participants.xlsx
```

This is the same "Last ned deltakerliste" export as the web UI (Standard,
Excel), fetched through iSonen's GraphQL API.

Lay out the timetable by hand in `schedule_events.csv`: one row per event group
with its merged categories, venue, and start and end time. There is no
automatic solver. The `track-meet-layout` skill (`.claude/skills/track-meet-layout/`)
seeds a first layout and lists every conflict in one pass. Validate each
revision and render the schedule with `from-events`:

```bash
opentrack scheduler from-events participants.xlsx schedule_events.csv \
    --arena <arena> --date <DD.MM.YYYY>
```

`from-events` stops at the first hard-constraint violation. When the layout
passes, it writes the HTML schedule grid. For hurdle events it also writes the
hurdle setup plan and `<schedule>_track_lanes.csv`.

If you do not have enough officials to run all field venues in parallel, declare
groups of event types that share officials/equipment with `--shared`. Each group
is comma-separated, and the flag can be repeated:

```bash
opentrack scheduler from-events participants.xlsx schedule_events.csv ... \
    --shared jt,dt,ht --shared hj,lj
```

Events inside a shared group must run one after another. The shared constraint
is additive: a Lengde event with `--shared hj,lj` still conflicts with a Tresteg
event at the jumping pit *and* with a Høyde event at the shared-officials
bucket. The display still shows each event under its natural venue.

`--sticky` (on by default) requires events of the same type to form a contiguous
block per venue, which rules out discus, hammer, discus at the throwing circle.
Track is exempt, because its ordering rules already decide the order. Lengde
and Høyde are exempt too (see `scheduler/CONSTRAINTS.md`). Pass `--no-sticky`
to turn the check off.

`opentrack scheduler from-events --help` lists the options that relax checks
for a particular meet, such as `--allow-conflicts` and `--swap-same-distance`.

### Sync events

Set start times and field attempts (API). When the schedule has merged track
groups, merging runs as a second Playwright phase; pass `--no-merge` to skip it.

```bash
opentrack admin schedule <opentrack-url> schedule.csv
```

Seed PB values for every entered competitor (API, no browser). Restrict to a
single event with `--event`/`--category`. OpenTrack only allows competitor edits
within 7 days of the competition finish date.

```bash
opentrack admin update-pbs <opentrack-url>
```

Seed start lists and draw track lanes by seed time. Run it after `schedule`
(merging rebuilds heats and discards earlier start lists) and after
`update-pbs` (the draw sorts on seeding performances).

```bash
opentrack admin seed <opentrack-url> schedule_events.csv \
    --track-lanes <schedule>_track_lanes.csv
```

Pass `--track-lanes` whenever `from-events` writes that file. Some heats cannot
be laned by seed time alone: a hurdle heat mixing setups needs an empty lane
between each distinct (distance, height) pair, and a sprint heat mixing block
starters with standing ones needs one between the age bands. Both come from the
scheduler's plan, so the start lists match what the crew rigs. Seeding still
decides who gets which lane inside a band.

The event CSV is optional but worth passing: seeding rebuilds the heats, so
`seed` re-asserts the merged track names as its final step. A merged heat that
keeps its primary's single-category name misnames every athlete merged into it,
e.g. "J12 60 meter" for a heat G13 and G14 also run in.

The draw picks lanes by race type: sprints down the straight take the middle
lanes outwards (4, 5, 3, 6, ...), bend races and relays keep the fastest off the
tightest bends (5, 6, 7, ...), and distance races (600m, and 1500m up) start as
a group at the kerb with everyone in lane 1. The 800m starts in lanes.

In Tromsøhallen, pass
`--lane-order 5,6,7,1,2,3,4,8 --avoid-lane 8 --avoid-lane 4:12 --avoid-lane 3:15`.
Heats fill lanes 5, 6 and 7 first, then 1 and 2. Lane 8 is avoided in every
heat, lane 4 from age 12 and lane 3 from age 15, so a heat only uses those
lanes when it needs every other lane. `--lane-order` applies to straight races,
and `--avoid-lane` takes `LANE` or `LANE:MIN_AGE`.

```bash
opentrack admin set-implements <opentrack-url> schedule.csv
```

`set-implements` updates the per-pool implement weight for every throwing
event (SP, DT, JT, HT) in the schedule. Run `update-pbs` first so athletes
are seeded into pools; otherwise the weight editor is empty and the command
will fail. This step runs through the browser.

**Run it after `seed`, not before.** Seeding rebuilds every pool, which clears
the weights, and they are browser-only so nothing can read them back to warn
you — the field cards just print an empty Vekt column. `seed` says so when the
meet has throwing events. Re-running needs `--no-checkpoint`, since the
checkpoint still believes the earlier run finished.

### Order

```
create → import-athletes → schedule → update-pbs → seed → set-implements → reports → publish
```

`create` hides the competition from public and hides its results and
competitors while it is set up. Publishing is manual: untick "Hide from public"
on the Competition details page, and "Hide results" and "Hide competitors" on
the Display page. Check the external entry link afterwards, since saving the
Display page has cleared it.

### Reports

```bash
opentrack reports start-lists <opentrack-url> --schedule schedule_events.csv
opentrack reports field-cards <opentrack-url> --schedule schedule_events.csv
opentrack reports competitors-by-club <opentrack-url>
```

`--schedule` adds a page for each FIFA row, with the standard headers and no
athletes, since FIFA is not on OpenTrack.

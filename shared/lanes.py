"""Which lanes a track race prefers, shared by the lane plan and the lane draw."""

import re
from collections.abc import Sequence

# Lane preference for staggered races, best-seeded first: the outer three, then
# the inner pair plus lane 8, and finally the two tightest bends.
STAGGERED_LANE_ORDER = [5, 6, 7, 3, 4, 8, 1, 2]


def is_staggered(discipline: str) -> bool:
    """Whether a race is run round a bend in lanes, so it starts staggered.

    Covers 200m-400m flat and hurdles, and all relays. Sprints down the
    straight (60m, 100m, 110H) are not staggered. Accepts OpenTrack codes
    ("200H", "4x100m") and scheduler names ("200m hekk", "4x60m stafett").
    """
    flat = re.match(r"^(\d+)(m|H|m hekk)$", discipline)
    if flat:
        return 200 <= int(flat.group(1)) <= 400
    return bool(re.match(r"^\d+x\d+m( stafett)?$", discipline))


def lane_preference(
    lanes: int,
    staggered: bool = False,
    avoid: Sequence[int] = (),
    order: Sequence[int] = (),
) -> list[int]:
    """Lane numbers in seeding preference order, fastest athlete first.

    Straight races draw the middle lanes first, working outwards and preferring
    the inner lane of each pair: 8 lanes give 4, 5, 3, 6, 2, 7, 1, 8.

    Staggered races draw 5, 6, 7 first, then 3, 4, 8, then 1, 2, keeping the
    fastest off the tightest bends.

    ``order`` replaces the straight order with a venue's own, best lane first;
    lanes it leaves out follow in their usual place. Staggered races ignore it.

    Lanes in ``avoid`` move to the end in the order given, so a heat only uses
    them when it needs every other lane, and the last one only when it needs
    them all.
    """
    if staggered:
        ranked = [lane for lane in STAGGERED_LANE_ORDER if lane <= lanes]
    else:
        straight = sorted(range(1, lanes + 1), key=lambda lane: (abs(2 * lane - lanes - 1), lane))
        venue = [lane for lane in order if lane <= lanes]
        ranked = venue + [lane for lane in straight if lane not in venue]
    return [lane for lane in ranked if lane not in avoid] + [lane for lane in avoid if lane in ranked]

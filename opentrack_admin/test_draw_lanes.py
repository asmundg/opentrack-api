"""Tests for lane drawing from seeding performances."""

from shared.lanes import is_staggered, lane_preference

from .sync import lanes_to_avoid, parse_avoid_lane, parse_lane_order, parse_seed_performance


def test_lane_preference_works_outwards_from_the_middle():
    assert lane_preference(8) == [4, 5, 3, 6, 2, 7, 1, 8]
    assert lane_preference(6) == [3, 4, 2, 5, 1, 6]
    assert lane_preference(1) == [1]


def test_staggered_races_draw_the_outer_lanes_first():
    assert lane_preference(8, staggered=True) == [5, 6, 7, 3, 4, 8, 1, 2]
    assert lane_preference(6, staggered=True) == [5, 6, 3, 4, 1, 2]


def test_only_races_round_a_bend_are_staggered():
    assert not is_staggered("60m")
    assert not is_staggered("100m")
    assert not is_staggered("110H")
    assert is_staggered("200m")
    assert is_staggered("400m")
    assert is_staggered("400H")
    assert is_staggered("4x100m")
    assert not is_staggered("800m")
    assert not is_staggered("LJ")
    assert is_staggered("200m hekk")
    assert is_staggered("4x60m stafett")
    assert not is_staggered("60m hekk")


def test_parse_seed_performance_handles_the_formats_opentrack_emits():
    assert parse_seed_performance("11.65") == 11.65
    assert parse_seed_performance("11,65") == 11.65
    assert parse_seed_performance("1:59.39") == 119.39
    assert parse_seed_performance("1:02:03.5") == 3723.5
    assert parse_seed_performance("") is None
    assert parse_seed_performance(None) is None
    assert parse_seed_performance("DNS") is None


def test_fastest_gets_the_middle_lane_and_unseeded_go_outside():
    rows = [
        {"bib": "15", "sp": "11.65"},
        {"bib": "23", "sp": "11.30"},
        {"bib": "26", "sp": None},
        {"bib": "17", "sp": "13.84"},
    ]
    ordered = sorted(
        rows,
        key=lambda r: (
            parse_seed_performance(r["sp"]) is None,
            parse_seed_performance(r["sp"]) or 0.0,
            r["bib"],
        ),
    )
    lanes = dict(zip([r["bib"] for r in ordered], lane_preference(8)))
    assert lanes == {"23": 4, "15": 5, "17": 3, "26": 6}


def test_avoided_lanes_are_drawn_last_in_the_given_order():
    assert lane_preference(8, avoid=[4]) == [5, 3, 6, 2, 7, 1, 8, 4]
    assert lane_preference(8, avoid=[3, 4]) == [5, 6, 2, 7, 1, 8, 3, 4]
    assert lane_preference(8, staggered=True, avoid=[4]) == [5, 6, 7, 3, 8, 1, 2, 4]


def test_each_avoided_lane_applies_from_its_own_age():
    def rows(*categories):
        return [{"category": c} for c in categories]

    tromsohallen = {4: 12, 3: 15}
    assert lanes_to_avoid(rows("J6", "G10", "J11"), tromsohallen) == []
    assert lanes_to_avoid(rows("G11", "J12"), tromsohallen) == [4]
    assert lanes_to_avoid(rows("G14"), tromsohallen) == [4]
    assert lanes_to_avoid(rows("G14", "J15"), tromsohallen) == [3, 4]
    assert lanes_to_avoid(rows("G17", "KS"), tromsohallen) == [3, 4]
    assert lanes_to_avoid(rows("G10"), {}) == []


def test_avoid_lane_option_takes_an_optional_minimum_age():
    assert parse_avoid_lane("4:12") == (4, 12)
    assert parse_avoid_lane("3") == (3, 0)


def test_a_venue_lane_order_replaces_the_straight_order():
    tromsohallen = [5, 6, 7, 1, 2, 3, 4, 8]
    assert lane_preference(8, order=tromsohallen, avoid=[8]) == [5, 6, 7, 1, 2, 3, 4, 8]
    assert lane_preference(8, order=tromsohallen, avoid=[4, 8]) == [5, 6, 7, 1, 2, 3, 4, 8]
    assert lane_preference(8, order=tromsohallen, avoid=[3, 4, 8]) == [5, 6, 7, 1, 2, 3, 4, 8]
    assert lane_preference(6, order=tromsohallen) == [5, 6, 1, 2, 3, 4]
    # Lanes the order leaves out keep their usual place after it.
    assert lane_preference(8, order=[5, 6]) == [5, 6, 4, 3, 2, 7, 1, 8]
    assert lane_preference(8, staggered=True, order=tromsohallen) == [5, 6, 7, 3, 4, 8, 1, 2]


def test_lane_order_option_is_a_comma_separated_list():
    assert parse_lane_order("5,6,7,1,2,3,4,8") == [5, 6, 7, 1, 2, 3, 4, 8]

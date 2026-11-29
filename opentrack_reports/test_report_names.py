from opentrack_reports.opentrack_utils import report_date_suffix


def test_report_names_carry_the_printed_day():
    assert report_date_suffix("2026-11-30", None) == "_2026-11-30"
    assert report_date_suffix("2026-05-30", 1) == "_2026-05-30"
    assert report_date_suffix("2026-05-30", 2) == "_2026-05-31"
    assert report_date_suffix("", 2) == "_day2"
    assert report_date_suffix("", None) == ""

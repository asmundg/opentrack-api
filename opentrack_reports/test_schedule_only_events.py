from opentrack_reports.opentrack_utils import add_schedule_only_events


def test_fifa_rows_become_empty_events(tmp_path):
    csv = tmp_path / "schedule_events.csv"
    csv.write_text(
        "event_group_id,event_type,categories,venue,start_time,end_time\n"
        "60m_KS,60m,Kvinner Senior,track,17:00,17:05\n"
        "60m_FIFA,60m,FIFA,track,18:00,18:05\n"
        "Kule_FIFA,Kule,FIFA,shot_put_circle,18:05,18:20\n",
        encoding="utf-8",
    )
    data = {"events": [{"eventId": "T7", "eventCode": "60"}]}

    add_schedule_only_events(data, csv)

    added = [
        (e["eventCode"], e["name"], e["r1Time"], e["maxFieldAttempts"], e["units"][0]["results"])
        for e in data["events"][1:]
    ]
    assert added == [
        ("60", "FIFA 60 meter", "18:00", 3, []),
        ("SP", "FIFA Kule", "18:05", 3, []),
    ]

from opentrack_admin.api import OpenTrackAPI


def test_patch_unit_omits_empty_weight():
    api = OpenTrackAPI("https://example.test", "token")
    sent = {}
    api._request = lambda method, url, json: sent.update(json)
    api.patch_unit(
        "https://example.test/unit/",
        results=[
            {"bib": "1", "lane": 4, "weight": ""},
            {"bib": "2", "lane": 5, "weight": "4.000"},
            {"bib": "3", "lane": 3, "weight": None},
        ],
    )
    assert sent["results"] == [
        {"bib": "1", "lane": 4},
        {"bib": "2", "lane": 5, "weight": "4.000"},
        {"bib": "3", "lane": 3, "weight": None},
    ]

from fpl_advisor.data.api_models import EntryHistoryEvent, ElementSummary


def test_entry_history_event_accepts_none_rank_fields():
    data = {
        "event": 16, "points": 50, "total_points": 900,
        "rank": None, "rank_sort": None, "overall_rank": None,
        "percentile_rank": None, "overall_rank_percentage": None,
        "bank": 50, "value": 1000,
        "event_transfers": 0, "event_transfers_cost": 0,
        "points_on_bench": 0,
    }
    ev = EntryHistoryEvent(**data)  # must not raise
    assert ev.rank_sort is None
    assert ev.percentile_rank is None
    assert ev.overall_rank_percentage is None


def test_element_summary_accepts_minimal_api_response():
    data = {
        "fixtures": [],
        "history": [{"round": 1, "minutes": 90, "total_points": 6}],
        "history_past": [],
    }
    es = ElementSummary(**data)  # must not raise
    assert es.id is None
    assert len(es.history) == 1
    assert es.fixtures == []
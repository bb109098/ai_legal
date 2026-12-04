"""Phase 2 may not search a window after another search in the same session."""
from types import SimpleNamespace

from ec_portal_client import ECPortalClient


def test_session_search_guard_refuses_a_second_search():
    session = SimpleNamespace()
    assert ECPortalClient.session_search_count(session) == 0
    ECPortalClient.mark_session_search(session)
    assert ECPortalClient.session_search_count(session) == 1
    res = ECPortalClient.session_already_searched_result()
    assert res["pdf_status"] == "SESSION_ALREADY_SEARCHED"
    # execute_ec_search should refuse before posting when require_fresh_session
    logs = []
    out = ECPortalClient.execute_ec_search(
        session=session,
        auth_token="x",
        csrf_token="x",
        captcha_code="x",
        sro_info={"sro_name": "Trichy Joint 1", "sro_id": "1", "zone_id": "1", "district_id": "1"},
        start_date="01-Jan-1975",
        end_date="24-Dec-1987",
        survey_items=[{"village_id": "1", "survey_no": "173", "subdivision_no": "2H"}],
        count_only=True,
        require_fresh_session=True,
        log_callback=logs.append,
    )
    assert out["pdf_status"] == "SESSION_ALREADY_SEARCHED"
    assert out["success"] is False
    assert any("SESSION_ALREADY_SEARCHED" in m for m in logs)

"""Excel validation (spec tests 1–5 plus extra edge cases)."""
from app.excel_validator import validate_workbook
from conftest import CREATOR_EMAIL, MANAGER_EMAIL, make_workbook


def _issues(res):
    return [(e.sheet, e.row, e.field) for e in res.errors]


def test_valid_workbook_passes():
    res = validate_workbook(make_workbook())
    assert res.ok, res.errors
    assert res.invitations[0]["post_deadline"] == "2026-12-15"
    assert res.creators[0]["standard_fee"] == 10000


def test_01_missing_creators_sheet():
    res = validate_workbook(make_workbook(drop_sheet="Creators"))
    assert not res.ok
    assert any("'Creators' is missing" in e.issue for e in res.errors)


def test_02_missing_invitations_sheet():
    res = validate_workbook(make_workbook(drop_sheet="Invitations"))
    assert not res.ok
    assert any("'Invitations' is missing" in e.issue for e in res.errors)


def test_03_invalid_creator_email():
    res = validate_workbook(make_workbook(creators=[["C001", "Riya", "riya-at-gmail", "Skincare", 10000, 14000]]))
    assert not res.ok
    assert ("Creators", 2, "email") in _issues(res)


def test_03b_placeholder_and_missing_creator_email():
    res = validate_workbook(make_workbook(creators=[
        ["C001", "Riya", "riya@example.com", "Skincare", 10000, 14000],
        ["C002", "Arjun", None, "Skincare", 8000, 9000]],
        invitations=[["INV-001", "C001", "Launch", "1 Reel", "2026-12-15", MANAGER_EMAIL]]))
    assert ("Creators", 2, "email") in _issues(res)
    assert ("Creators", 3, "email") in _issues(res)


def test_04_invalid_manager_email():
    res = validate_workbook(make_workbook(invitations=[
        ["INV-001", "C001", "Glow Serum Launch", "1 Reel", "2026-12-15", "not-an-email"]]))
    assert not res.ok
    assert ("Invitations", 2, "manager_email") in _issues(res)


def test_04b_missing_manager_email():
    res = validate_workbook(make_workbook(invitations=[
        ["INV-001", "C001", "Glow Serum Launch", "1 Reel", "2026-12-15", None]]))
    assert ("Invitations", 2, "manager_email") in _issues(res)


def test_05_unknown_creator():
    res = validate_workbook(make_workbook(invitations=[
        ["INV-001", "C999", "Glow Serum Launch", "1 Reel", "2026-12-15", MANAGER_EMAIL]]))
    assert not res.ok
    assert ("Invitations", 2, "creator_id") in _issues(res)
    assert "unknown creator" in res.errors[0].issue


def test_fee_rules_and_duplicates():
    res = validate_workbook(make_workbook(
        creators=[["C001", "Riya", CREATOR_EMAIL, "Skincare", "abc", 14000],
                  ["C001", "Riya2", "riya2@glowtest.in", "Skincare", 10000, 9000],
                  ["C003", "Neha", "neha@glowtest.in", "Skincare", 10000, 9000],
                  ["C004", "Zero", "zero@glowtest.in", "Skincare", 0, 1000]],
        invitations=[["INV-001", "C001", "Launch", "1 Reel", "2026-12-15", MANAGER_EMAIL],
                     ["INV-001", "C001", "Launch", "1 Reel", "2026-12-15", MANAGER_EMAIL],
                     ["INV-003", "C003", "", "", "", MANAGER_EMAIL]]))
    issues = _issues(res)
    assert ("Creators", 2, "standard_fee") in issues
    assert ("Creators", 3, "creator_id") in issues           # duplicate creator id
    assert ("Creators", 4, "max_fee") in issues              # max < standard
    assert ("Creators", 5, "standard_fee") in issues         # zero fee
    assert ("Invitations", 3, "invite_id") in issues         # duplicate invite id
    assert ("Invitations", 4, "campaign") in issues
    assert ("Invitations", 4, "deliverables") in issues
    assert ("Invitations", 4, "post_deadline") in issues


def test_missing_column_reported():
    res = validate_workbook(make_workbook(creator_headers=["creator_id", "name", "email", "niche", "standard_fee"],
                                          creators=[["C001", "Riya", CREATOR_EMAIL, "Skincare", 10000]]))
    assert ("Creators", 1, "max_fee") in _issues(res)


def test_already_processed_invite_id_rejected():
    res = validate_workbook(make_workbook(), existing_invite_ids=["INV-001"])
    assert not res.ok
    assert "already been processed" in res.errors[0].issue


def test_not_an_excel_file():
    res = validate_workbook(b"hello, this is not a workbook")
    assert not res.ok

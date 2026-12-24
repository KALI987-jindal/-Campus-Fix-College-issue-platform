"""
Regression tests for issue and suggestion upvote integrity and duplicate prevention.

Covers:
- Single issue upvote creation and accurate count
- Removing an issue upvote and repeated toggle behavior without duplicate records
- Independent issue upvotes from multiple users
- Single, repeated, and multi-user suggestion upvotes
- Database-level composite UniqueConstraint enforcement on Upvote and SuggestionUpvote
- Concurrent/duplicate TOCTOU insertion handling (IntegrityError rollback, 409, count intact)
"""

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Query

from app.models.interactions import Upvote
from app.models.issue import Issue
from app.models.suggestion import Suggestion, SuggestionUpvote
from tests.conftest import _auth_header


def _create_issue(client, user, department, title="Leaking Pipe in Corridor"):
    resp = client.post(
        "/api/v1/issues",
        json={
            "title": title,
            "description": "Water leaking near stairwell.",
            "scope": "DEPARTMENT_ONLY",
            "academic_department_id": department.id,
            "service_trade": "PLUMBING",
            "priority": "MEDIUM",
            "location_room_or_block": "Block B, 2nd Floor",
        },
        headers=_auth_header(user),
    )
    assert resp.status_code == 200
    return resp.json()["id"]


def _create_suggestion(client, user, title="Add Solar Charging Benches"):
    resp = client.post(
        "/api/v1/suggestions",
        json={
            "title": title,
            "description": "Install outdoor charging benches near the quad.",
            "category": "INFRASTRUCTURE",
        },
        headers=_auth_header(user),
    )
    assert resp.status_code == 200
    return resp.json()["id"]


def test_issue_upvote_once_toggle_off_and_repeat(client, db, student_a, student_b, department):
    """A user can upvote once, remove on second call, and repeat without duplicate DB rows."""
    issue_id = _create_issue(client, student_a, department)

    # First upvote casts vote
    up1 = client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(student_b))
    assert up1.status_code == 200
    assert up1.json() == {"issue_id": issue_id, "upvotes_count": 1, "upvoted": True}
    assert db.query(Upvote).filter(Upvote.issue_id == issue_id, Upvote.user_id == student_b.id).count() == 1

    # Second call removes upvote
    down1 = client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(student_b))
    assert down1.status_code == 200
    assert down1.json() == {"issue_id": issue_id, "upvotes_count": 0, "upvoted": False}
    assert db.query(Upvote).filter(Upvote.issue_id == issue_id, Upvote.user_id == student_b.id).count() == 0

    # Re-upvoting creates exactly 1 row and keeps count accurate
    up2 = client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(student_b))
    assert up2.status_code == 200
    assert up2.json() == {"issue_id": issue_id, "upvotes_count": 1, "upvoted": True}
    assert db.query(Upvote).filter(Upvote.issue_id == issue_id, Upvote.user_id == student_b.id).count() == 1


def test_different_users_can_independently_upvote_issue(
    client, db, student_a, student_b, teacher_same_dept, department
):
    """Distinct users can independently upvote the same issue with accurate total count."""
    issue_id = _create_issue(client, student_a, department)

    for expected_count, user in enumerate((student_a, student_b, teacher_same_dept), start=1):
        resp = client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(user))
        assert resp.status_code == 200
        assert resp.json()["upvoted"] is True
        assert resp.json()["upvotes_count"] == expected_count

    assert db.query(Upvote).filter(Upvote.issue_id == issue_id).count() == 3

    # Removing one user's upvote leaves the other two intact
    remove_resp = client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(student_b))
    assert remove_resp.status_code == 200
    assert remove_resp.json() == {"issue_id": issue_id, "upvotes_count": 2, "upvoted": False}
    assert db.query(Upvote).filter(Upvote.issue_id == issue_id).count() == 2


def test_suggestion_upvote_toggle_and_multi_user_accuracy(
    client, db, student_a, student_b, teacher_same_dept
):
    """Suggestion upvotes support toggling and multi-user counts without duplicate rows."""
    suggestion_id = _create_suggestion(client, student_a)

    for expected_count, user in enumerate((student_a, student_b, teacher_same_dept), start=1):
        resp = client.post(
            f"/api/v1/suggestions/{suggestion_id}/upvote",
            headers=_auth_header(user),
        )
        assert resp.status_code == 200
        assert resp.json() == {
            "suggestion_id": suggestion_id,
            "upvotes_count": expected_count,
            "upvoted": True,
        }

    assert db.query(SuggestionUpvote).filter(SuggestionUpvote.suggestion_id == suggestion_id).count() == 3

    # Toggle off for student_a
    off_resp = client.post(
        f"/api/v1/suggestions/{suggestion_id}/upvote",
        headers=_auth_header(student_a),
    )
    assert off_resp.status_code == 200
    assert off_resp.json() == {
        "suggestion_id": suggestion_id,
        "upvotes_count": 2,
        "upvoted": False,
    }
    assert db.query(SuggestionUpvote).filter(SuggestionUpvote.suggestion_id == suggestion_id).count() == 2


def test_database_unique_constraint_prevents_duplicate_issue_upvote(db, student_a, student_b, department):
    """The database schema must enforce uniqueness on Upvote(issue_id, user_id)."""
    issue = Issue(
        title="Broken Fan",
        description="Ceiling fan wobbles",
        academic_department_id=department.id,
        location_room_or_block="Room 102",
        reported_by_user_id=student_a.id,
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)

    db.add(Upvote(issue_id=issue.id, user_id=student_b.id))
    db.commit()

    db.add(Upvote(issue_id=issue.id, user_id=student_b.id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    assert db.query(Upvote).filter(Upvote.issue_id == issue.id, Upvote.user_id == student_b.id).count() == 1


def test_database_unique_constraint_prevents_duplicate_suggestion_upvote(db, student_a, student_b):
    """The database schema must enforce uniqueness on SuggestionUpvote(suggestion_id, user_id)."""
    suggestion = Suggestion(
        title="Night Canteen",
        description="Keep canteen open during exams.",
        submitted_by_user_id=student_a.id,
    )
    db.add(suggestion)
    db.commit()
    db.refresh(suggestion)

    db.add(SuggestionUpvote(suggestion_id=suggestion.id, user_id=student_b.id))
    db.commit()

    db.add(SuggestionUpvote(suggestion_id=suggestion.id, user_id=student_b.id))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()

    assert (
        db.query(SuggestionUpvote)
        .filter(SuggestionUpvote.suggestion_id == suggestion.id, SuggestionUpvote.user_id == student_b.id)
        .count()
        == 1
    )


def test_issue_upvote_race_condition_rolls_back_and_rejects_duplicate(
    client, db, monkeypatch, student_a, student_b, department
):
    """
    Simulate a TOCTOU race where two simultaneous requests both see existing_upvote=None.
    The database UniqueConstraint and IntegrityError handler must reject the duplicate insert,
    roll back the transaction, keep upvotes_count at 1, and avoid a false success response.
    """
    issue_id = _create_issue(client, student_a, department)

    first = client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(student_b))
    assert first.status_code == 200
    assert first.json()["upvotes_count"] == 1

    orig_first = Query.first

    def _stale_upvote_lookup(self):
        if self.column_descriptions and self.column_descriptions[0].get("entity") is Upvote:
            return None
        return orig_first(self)

    monkeypatch.setattr(Query, "first", _stale_upvote_lookup)

    race_resp = client.post(f"/api/v1/issues/{issue_id}/upvote", headers=_auth_header(student_b))
    assert race_resp.status_code == 409

    monkeypatch.undo()
    db.expire_all()

    issue = db.query(Issue).filter(Issue.id == issue_id).first()
    assert issue.upvotes_count == 1
    assert db.query(Upvote).filter(Upvote.issue_id == issue_id, Upvote.user_id == student_b.id).count() == 1


def test_suggestion_upvote_race_condition_rolls_back_and_rejects_duplicate(
    client, db, monkeypatch, student_a, student_b
):
    """
    Simulate a TOCTOU race on suggestion upvote: must roll back on IntegrityError,
    keep upvotes_count at 1, keep 1 DB row, and return HTTP 409 instead of 200/500.
    """
    suggestion_id = _create_suggestion(client, student_a)

    first = client.post(
        f"/api/v1/suggestions/{suggestion_id}/upvote",
        headers=_auth_header(student_b),
    )
    assert first.status_code == 200
    assert first.json()["upvotes_count"] == 1

    orig_first = Query.first

    def _stale_suggestion_upvote_lookup(self):
        if self.column_descriptions and self.column_descriptions[0].get("entity") is SuggestionUpvote:
            return None
        return orig_first(self)

    monkeypatch.setattr(Query, "first", _stale_suggestion_upvote_lookup)

    race_resp = client.post(
        f"/api/v1/suggestions/{suggestion_id}/upvote",
        headers=_auth_header(student_b),
    )
    assert race_resp.status_code == 409

    monkeypatch.undo()
    db.expire_all()

    suggestion = db.query(Suggestion).filter(Suggestion.id == suggestion_id).first()
    assert suggestion.upvotes_count == 1
    assert (
        db.query(SuggestionUpvote)
        .filter(SuggestionUpvote.suggestion_id == suggestion_id, SuggestionUpvote.user_id == student_b.id)
        .count()
        == 1
    )

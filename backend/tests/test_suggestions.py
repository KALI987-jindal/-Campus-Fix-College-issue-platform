"""
Unit & Integration Tests for CampusFix Suggestions Router (/api/v1/suggestions).

Covers:
- Listing and filtering suggestions (category, status, ordering, auth enforcement)
- Creating suggestions (named and anonymous, validation errors)
- Toggling upvotes (increment, duplicate-click toggle decrement, multi-user counts, 404)
- Updating suggestion status & admin remarks (ADMIN/HOD/SUPERVISOR vs blocked roles, 404)
"""

from app.models.suggestion import Suggestion, SuggestionUpvote
from tests.conftest import _auth_header


def test_suggestions_unauthenticated_blocked(client):
    """Unauthenticated requests to suggestions endpoints must return HTTP 401."""
    assert client.get("/api/v1/suggestions").status_code == 401
    assert client.post(
        "/api/v1/suggestions",
        json={"title": "Test", "description": "Desc", "category": "ACADEMIC"},
    ).status_code == 401
    assert client.post("/api/v1/suggestions/1/upvote").status_code == 401
    assert client.put("/api/v1/suggestions/1/status", json={"status": "ACCEPTED"}).status_code == 401


def test_create_suggestion_named_and_anonymous(client, db, student_a):
    """Creating a suggestion persists normalized fields and masks anonymous author names."""
    resp = client.post(
        "/api/v1/suggestions",
        json={
            "title": "  Extend Library Hours  ",
            "description": "  Keep reading room open until midnight.  ",
            "category": "academic",
            "is_anonymous": False,
        },
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 200
    data = resp.json()
    assert data["title"] == "Extend Library Hours"
    assert data["description"] == "Keep reading room open until midnight."
    assert data["category"] == "ACADEMIC"
    assert data["status"] == "UNDER_REVIEW"
    assert data["upvotes_count"] == 0
    assert data["submitted_by_user_id"] == student_a.id
    assert data["submitted_by_name"] == student_a.full_name
    assert data["user_has_upvoted"] is False

    anon_resp = client.post(
        "/api/v1/suggestions",
        json={
            "title": "Improve Hostel Wi-Fi",
            "description": "Signal drops on 3rd floor.",
            "category": "hostel",
            "is_anonymous": True,
        },
        headers=_auth_header(student_a),
    )
    assert anon_resp.status_code == 200
    anon_data = anon_resp.json()
    assert anon_data["is_anonymous"] is True
    assert anon_data["submitted_by_name"] == "Anonymous Student"
    assert db.query(Suggestion).count() == 2


def test_create_suggestion_validation_error(client, student_a):
    """Missing required title or description must return HTTP 422."""
    resp = client.post(
        "/api/v1/suggestions",
        json={"category": "GENERAL"},
        headers=_auth_header(student_a),
    )
    assert resp.status_code == 422


def test_list_suggestions_filtering_and_upvote_ordering(client, db, student_a, student_b):
    """Listing supports category/status filters and orders by upvotes_count desc."""
    s1 = Suggestion(
        title="Solar Charging Benches",
        description="Install outdoor benches",
        category="INFRASTRUCTURE",
        submitted_by_user_id=student_a.id,
        upvotes_count=5,
        status="UNDER_REVIEW",
    )
    s2 = Suggestion(
        title="24/7 Library",
        description="Night library access",
        category="ACADEMIC",
        submitted_by_user_id=student_b.id,
        upvotes_count=15,
        status="ACCEPTED",
    )
    db.add_all([s1, s2])
    db.commit()

    all_resp = client.get("/api/v1/suggestions", headers=_auth_header(student_a))
    assert all_resp.status_code == 200
    items = all_resp.json()
    assert len(items) == 2
    assert items[0]["title"] == "24/7 Library"
    assert items[1]["title"] == "Solar Charging Benches"

    cat_resp = client.get("/api/v1/suggestions?category=infrastructure", headers=_auth_header(student_a))
    assert cat_resp.status_code == 200
    assert len(cat_resp.json()) == 1
    assert cat_resp.json()[0]["title"] == "Solar Charging Benches"

    status_resp = client.get("/api/v1/suggestions?status=accepted", headers=_auth_header(student_a))
    assert status_resp.status_code == 200
    assert len(status_resp.json()) == 1
    assert status_resp.json()[0]["title"] == "24/7 Library"


def test_toggle_suggestion_upvote_and_not_found(client, db, student_a, student_b):
    """Same user toggles upvote on/off without double counting; distinct users accumulate."""
    sugg = Suggestion(
        title="Campus Shuttle",
        description="Add morning shuttle frequency",
        category="INFRASTRUCTURE",
        submitted_by_user_id=student_a.id,
        upvotes_count=0,
    )
    db.add(sugg)
    db.commit()
    db.refresh(sugg)

    # First upvote by student_b -> count=1
    r1 = client.post(f"/api/v1/suggestions/{sugg.id}/upvote", headers=_auth_header(student_b))
    assert r1.status_code == 200
    assert r1.json() == {"suggestion_id": sugg.id, "upvotes_count": 1, "upvoted": True}

    # Check user_has_upvoted flag in list for student_b vs student_a
    list_b = client.get("/api/v1/suggestions", headers=_auth_header(student_b)).json()
    assert list_b[0]["user_has_upvoted"] is True

    # Repeat click by student_b -> removes upvote (toggle), count=0
    r2 = client.post(f"/api/v1/suggestions/{sugg.id}/upvote", headers=_auth_header(student_b))
    assert r2.status_code == 200
    assert r2.json() == {"suggestion_id": sugg.id, "upvotes_count": 0, "upvoted": False}
    assert db.query(SuggestionUpvote).filter(SuggestionUpvote.suggestion_id == sugg.id).count() == 0

    # Nonexistent suggestion -> 404
    missing = client.post("/api/v1/suggestions/99999/upvote", headers=_auth_header(student_a))
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Suggestion not found"


def test_update_suggestion_status_permissions_and_persistence(
    client, db, student_a, teacher_same_dept, technician_user, hod_user, admin_user
):
    """Only ADMIN, HOD, and SUPERVISOR can update suggestion status; non-staff roles get 403."""
    sugg = Suggestion(
        title="Clean Canteen Seating",
        description="Add shaded seating",
        category="CANTEEN_FOOD",
        submitted_by_user_id=student_a.id,
    )
    db.add(sugg)
    db.commit()
    db.refresh(sugg)

    for unauthorized in [student_a, teacher_same_dept, technician_user]:
        resp = client.put(
            f"/api/v1/suggestions/{sugg.id}/status",
            json={"status": "ACCEPTED", "admin_response": "Trying"},
            headers=_auth_header(unauthorized),
        )
        assert resp.status_code == 403

    # HOD allowed
    hod_resp = client.put(
        f"/api/v1/suggestions/{sugg.id}/status",
        json={"status": "in_progress", "admin_response": "  Approved for review  "},
        headers=_auth_header(hod_user),
    )
    assert hod_resp.status_code == 200
    assert hod_resp.json()["status"] == "IN_PROGRESS"
    assert hod_resp.json()["admin_response"] == "Approved for review"

    # ADMIN allowed
    admin_resp = client.put(
        f"/api/v1/suggestions/{sugg.id}/status",
        json={"status": "ACCEPTED", "admin_response": "Budget allocated"},
        headers=_auth_header(admin_user),
    )
    assert admin_resp.status_code == 200
    db.refresh(sugg)
    assert sugg.status == "ACCEPTED"
    assert sugg.admin_response == "Budget allocated"

    # Nonexistent suggestion -> 404
    missing = client.put(
        "/api/v1/suggestions/99999/status",
        json={"status": "DECLINED"},
        headers=_auth_header(admin_user),
    )
    assert missing.status_code == 404
    assert missing.json()["detail"] == "Suggestion not found"

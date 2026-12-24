"""
Phase 64 tests:
1. Alembic 0004 -> 0005_notifications -> downgrade -> re-upgrade on scratch SQLite DB.
2. Persistent notification records & durable read receipts across engine/session restarts.
3. Duplicate proof-upload notification deduplication & idempotent repeated syncs.
4. Unique constraint enforcement & FK cascade behavior.
"""

from datetime import datetime, timedelta
from pathlib import Path
import sqlite3

from alembic import command
from alembic.config import Config
import pytest
import sqlalchemy as sa
from sqlalchemy.orm import sessionmaker

from app.models.department import Department
from app.models.interactions import BroadcastNotice, Comment, Notification
from app.models.issue import Issue
from app.models.user import User
from app.services.auth_service import hash_password
from app.services.notification_service import (
    get_notifications_payload,
    mark_all_notifications_read,
    mark_notification_read,
    sync_user_notifications,
)
from tests.conftest import _auth_header

BACKEND_DIR = Path(__file__).resolve().parent.parent
ALEMBIC_INI_PATH = BACKEND_DIR / "alembic.ini"


def _cfg(db_path: Path) -> Config:
    cfg = Config(str(ALEMBIC_INI_PATH))
    cfg.set_main_option("sqlalchemy.url", f"sqlite:///{db_path.as_posix()}")
    return cfg


def test_alembic_0005_notifications_upgrade_constraints_downgrade_reupgrade(tmp_path):
    scratch_db = tmp_path / "scratch_0005.db"
    cfg = _cfg(scratch_db)

    command.upgrade(cfg, "0004_upload_records")
    con = sqlite3.connect(str(scratch_db))
    con.execute("PRAGMA foreign_keys = ON")
    con.execute("INSERT INTO departments (id, name, code, building_name) VALUES (1, 'Eng', 'ENG', 'B1')")
    con.execute(
        "INSERT INTO users (id, full_name, email, hashed_password, role, academic_department_id) "
        "VALUES (1, 'Alice', 'alice@test.local', 'hash', 'STUDENT', 1)"
    )
    con.execute(
        "INSERT INTO issues (id, title, description, scope, academic_department_id, service_trade, priority, status, reported_by_user_id, location_room_or_block, upvotes_count) "
        "VALUES (1, 'Leak', 'Pipe leak', 'DEPARTMENT_ONLY', 1, 'PLUMBING', 'HIGH', 'SUBMITTED', 1, 'R1', 0)"
    )
    con.commit()
    con.close()

    command.upgrade(cfg, "0005_notifications")

    eng = sa.create_engine(f"sqlite:///{scratch_db.as_posix()}")
    insp = sa.inspect(eng)
    assert "notifications" in insp.get_table_names()
    uqs = {uq["name"]: uq["column_names"] for uq in insp.get_unique_constraints("notifications")}
    assert uqs.get("uq_notification_recipient_key") == ["recipient_user_id", "notification_key"]
    idxs = {ix["name"] for ix in insp.get_indexes("notifications")}
    assert {
        "ix_notifications_id",
        "ix_notifications_notification_key",
        "ix_notifications_recipient_user_id",
        "ix_notifications_issue_id",
        "ix_notifications_is_read",
        "ix_notifications_created_at",
        "ix_notifications_recipient_created",
        "ix_notifications_recipient_unread",
    }.issubset(idxs)
    eng.dispose()

    con = sqlite3.connect(str(scratch_db))
    con.execute("PRAGMA foreign_keys = ON")
    con.execute(
        "INSERT INTO notifications (notification_key, recipient_user_id, category, title, message, severity, issue_id, is_read, created_at) "
        "VALUES ('issue-submitted:1', 1, 'new_issue', 'Submitted', 'Body', 'info', 1, 0, '2026-12-23 00:00:00')"
    )
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(
            "INSERT INTO notifications (notification_key, recipient_user_id, category, title, message, severity, issue_id, is_read, created_at) "
            "VALUES ('issue-submitted:1', 1, 'new_issue', 'Dup', 'Dup', 'info', 1, 0, '2026-12-23 00:00:00')"
        )
    con.rollback()
    # Invalid recipient FK must fail
    with pytest.raises(sqlite3.IntegrityError):
        con.execute(
            "INSERT INTO notifications (notification_key, recipient_user_id, category, title, message, severity, issue_id, is_read, created_at) "
            "VALUES ('issue-submitted:9', 999, 'new_issue', 'Bad', 'Bad', 'info', 1, 0, '2026-12-23 00:00:00')"
        )
    con.rollback()
    assert con.execute("SELECT COUNT(*) FROM issues").fetchone()[0] == 1
    assert con.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert con.execute("PRAGMA foreign_key_check").fetchall() == []
    con.close()

    # Downgrade cleanly removes only notifications while keeping existing issue row
    command.downgrade(cfg, "0004_upload_records")
    con_d = sqlite3.connect(str(scratch_db))
    assert "notifications" not in {
        r[0] for r in con_d.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert con_d.execute("SELECT COUNT(*) FROM issues").fetchone()[0] == 1
    assert con_d.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    con_d.close()

    # Re-upgrade restores notifications table cleanly
    command.upgrade(cfg, "head")
    con_u = sqlite3.connect(str(scratch_db))
    assert "notifications" in {
        r[0] for r in con_u.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    }
    assert con_u.execute("PRAGMA integrity_check").fetchone() == ("ok",)
    assert con_u.execute("PRAGMA foreign_key_check").fetchall() == []
    con_u.close()


def test_read_receipts_persist_across_engine_restart_and_sync_is_idempotent(tmp_path):
    """Simulates a complete backend process restart using two independent SQLAlchemy engines."""
    db_file = tmp_path / "restart_persist.db"
    command.upgrade(_cfg(db_file), "head")

    # Engine 1 ("before restart")
    eng1 = sa.create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Sess1 = sessionmaker(autocommit=False, autoflush=False, bind=eng1)
    with Sess1() as db1:
        dept = Department(name="CSE", code="CSE", building_name="Block A")
        db1.add(dept)
        db1.commit()
        db1.refresh(dept)

        student = User(
            full_name="Stu",
            email="stu.p64@college.edu",
            hashed_password=hash_password("pw12345678"),
            role="STUDENT",
            academic_department_id=dept.id,
        )
        admin = User(
            full_name="Adm",
            email="adm.p64@college.edu",
            hashed_password=hash_password("pw12345678"),
            role="ADMIN",
        )
        db1.add_all([student, admin])
        db1.commit()
        db1.refresh(student)
        db1.refresh(admin)

        issue = Issue(
            title="AC Fault",
            description="Not cooling",
            scope="DEPARTMENT_ONLY",
            academic_department_id=dept.id,
            service_trade="ELECTRICAL",
            priority="HIGH",
            status="SUBMITTED",
            reported_by_user_id=student.id,
            location_room_or_block="Room 202",
            sla_deadline=datetime.utcnow() + timedelta(hours=12),
        )
        notice = BroadcastNotice(
            title="Campus Power Test",
            message="Brief outage at 6pm",
            scope="CAMPUS_WIDE",
            is_active=True,
            created_by_user_id=admin.id,
        )
        db1.add_all([issue, notice])
        db1.commit()
        db1.refresh(issue)

        p1 = get_notifications_payload(db1, student)
        assert p1["persistence_mode"] == "database"
        assert p1["unread_count"] == 2
        row_count_first = db1.query(Notification).filter(Notification.recipient_user_id == student.id).count()
        assert row_count_first == 2

        # Repeated sync must create zero duplicates
        sync_user_notifications(db1, student)
        sync_user_notifications(db1, student)
        assert db1.query(Notification).filter(Notification.recipient_user_id == student.id).count() == 2

        # Mark one notification read
        mark_notification_read(db1, student, f"issue-submitted:{issue.id}")
        student_id = student.id
        issue_id = issue.id
        notice_id = notice.id
    eng1.dispose()

    # Engine 2 ("after backend restart")
    eng2 = sa.create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Sess2 = sessionmaker(autocommit=False, autoflush=False, bind=eng2)
    with Sess2() as db2:
        stu2 = db2.query(User).filter(User.id == student_id).first()
        p2 = get_notifications_payload(db2, stu2)
        assert p2["persistence_mode"] == "database"
        assert p2["unread_count"] == 1
        by_id = {n["id"]: n for n in p2["notifications"]}
        assert by_id[f"issue-submitted:{issue_id}"]["is_read"] is True
        assert by_id[f"broadcast:{notice_id}"]["is_read"] is False
        assert db2.query(Notification).filter(Notification.recipient_user_id == student_id).count() == 2

        mark_all_notifications_read(db2, stu2)
    eng2.dispose()

    # Engine 3 ("second restart") confirms mark-all-read persisted
    eng3 = sa.create_engine(f"sqlite:///{db_file.as_posix()}", connect_args={"check_same_thread": False})
    Sess3 = sessionmaker(autocommit=False, autoflush=False, bind=eng3)
    with Sess3() as db3:
        stu3 = db3.query(User).filter(User.id == student_id).first()
        p3 = get_notifications_payload(db3, stu3)
        assert p3["unread_count"] == 0
        assert all(n["is_read"] for n in p3["notifications"])
    eng3.dispose()


def test_duplicate_proof_upload_notifications_are_deduplicated(client, db, department, student_a, technician_user, admin_user):
    issue = Issue(
        title="Washbasin Pipe Choked",
        description="Drain blocked",
        scope="CAMPUS_WIDE",
        academic_department_id=department.id,
        service_trade="PLUMBING",
        priority="HIGH",
        status="RESOLVED",
        reported_by_user_id=student_a.id,
        assigned_technician_id=technician_user.id,
        location_room_or_block="Block B 301",
        resolution_proof_url="/uploads/proof_dedupe.png",
        resolution_note="Replaced compression valve.",
        resolved_at=datetime.utcnow(),
        sla_deadline=datetime.utcnow() + timedelta(hours=12),
    )
    db.add(issue)
    db.commit()
    db.refresh(issue)

    # Auto-log comments created by proof upload retries
    db.add_all(
        [
            Comment(
                issue_id=issue.id,
                user_id=technician_user.id,
                message="[REPAIRED & RESOLVED]: Proof photo uploaded (/uploads/proof_dedupe.png). Note: Valve replaced.",
                is_staff_only_note=False,
            ),
            Comment(
                issue_id=issue.id,
                user_id=technician_user.id,
                message="[REPAIRED & RESOLVED]: Proof photo uploaded (/uploads/proof_dedupe_v2.png). Note: Re-tested.",
                is_staff_only_note=False,
            ),
        ]
    )
    db.commit()

    # Admin gets exactly ONE proof/resolved notification for this issue, not 3
    res_admin = client.get("/api/v1/notifications", headers=_auth_header(admin_user))
    assert res_admin.status_code == 200
    body = res_admin.json()
    assert body["persistence_mode"] == "database"
    proof_items = [
        n
        for n in body["notifications"]
        if n["issue_id"] == issue.id and n["category"] in {"proof", "resolved", "verification"}
    ]
    assert len(proof_items) == 1
    assert proof_items[0]["id"] == f"issue-resolved:{issue.id}"
    assert "/uploads/" not in proof_items[0]["message"]

    # Student gets exactly ONE verification notification (no duplicate proof comment)
    res_stu = client.get("/api/v1/notifications", headers=_auth_header(student_a))
    assert res_stu.status_code == 200
    stu_proof_items = [
        n
        for n in res_stu.json()["notifications"]
        if n["issue_id"] == issue.id and n["category"] in {"proof", "resolved", "verification"}
    ]
    assert len(stu_proof_items) == 1
    assert stu_proof_items[0]["id"] == f"issue-verify:{issue.id}"

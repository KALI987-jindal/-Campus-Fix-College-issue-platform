"""
CampusFix — Isolated Public Demo Sandbox Seeder (SQLite-Only, Alembic-Safe)

Seeds fictional departments, users, issues, comments, upvotes, suggestions, and
broadcast notices into an isolated, already-migrated SQLite database intended
strictly for PUBLIC_DEMO_MODE=true (e.g., sqlite:////tmp/campus_fix_demo.db).

Safety guarantees:
- Requires PUBLIC_DEMO_MODE=true, non-production ENVIRONMENT, and CAMPUS_FIX_DEMO=0.
- SQLite-only: rejects PostgreSQL, other server dialects, ':memory:', and URI query strings.
- Never targets production database filename 'campus_fix.db'.
- Never calls Base.metadata.drop_all() or Base.metadata.create_all().
- Verifies exact Alembic schema revision ('0006_seed_official_departments') read-only before writing.
- Runs in a single transaction with full rollback on error.
- Reconciles every fixture entity by natural key (safe to re-run after partial states).
- Generates an unguessable CSPRNG password hash per run (no hardcoded passwords or secrets).
- Never attaches broken /uploads/ proof-photo references.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path
import secrets
import sqlite3
import sys
from typing import Optional
from urllib.parse import quote

BACKEND_DIR = Path(__file__).resolve().parent.parent
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from sqlalchemy import create_engine, func, text
from sqlalchemy.engine import URL, make_url
from sqlalchemy.orm import Session

EXPECTED_DEMO_REVISION = "0006_seed_official_departments"
REQUIRED_TABLES = (
    "alembic_version",
    "departments",
    "users",
    "issues",
    "comments",
    "upvotes",
    "suggestions",
    "suggestion_upvotes",
    "broadcast_notices",
    "notifications",
)


class PublicDemoSeedError(RuntimeError):
    """Sanitized operational error raised when public demo seeding cannot proceed safely."""


def _utc_now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _contains_production_sqlite_filename(raw_path: Path, resolved_path: Optional[Path] = None) -> bool:
    candidates = [raw_path]
    if resolved_path is not None:
        candidates.append(resolved_path)
    else:
        try:
            candidates.append(raw_path.resolve(strict=False))
        except OSError:
            pass
    for candidate in candidates:
        if any(part.lower() == "campus_fix.db" for part in candidate.parts):
            return True
    return False


def _resolve_sqlite_target(raw_database_url: str) -> Path:
    from app.config import normalize_database_url

    cleaned = normalize_database_url(raw_database_url or "")
    if not cleaned:
        raise PublicDemoSeedError("DATABASE_URL must be explicitly set to a SQLite file path.")

    try:
        parsed = make_url(cleaned)
    except Exception as exc:
        raise PublicDemoSeedError("Invalid DATABASE_URL supplied to public demo seeder.") from exc

    if parsed.get_backend_name() != "sqlite":
        raise PublicDemoSeedError(
            "Public demo seeder supports SQLite databases only (PostgreSQL is forbidden)."
        )

    if parsed.query:
        raise PublicDemoSeedError(
            "SQLite URI query parameters are not permitted in public demo DATABASE_URL."
        )

    db_name = (parsed.database or "").strip()
    if not db_name or db_name == ":memory:" or db_name.lower().startswith("file:"):
        raise PublicDemoSeedError(
            "Public demo seeder requires an existing file-backed SQLite database."
        )

    raw_path = Path(db_name)
    resolved = raw_path.resolve(strict=False)
    if _contains_production_sqlite_filename(raw_path, resolved):
        raise PublicDemoSeedError(
            "Refusing to seed production database 'campus_fix.db'."
        )
    if not resolved.exists() or not resolved.is_file():
        raise PublicDemoSeedError(
            f"SQLite demo database does not exist yet: {resolved.as_posix()}. "
            "Run 'alembic upgrade head' before running seed_public_demo.py."
        )
    return resolved


def _verify_sqlite_schema_and_revision(sqlite_path: Path) -> str:
    from app.migration_preflight import get_expected_alembic_head

    expected_head, _ = get_expected_alembic_head()
    if expected_head != EXPECTED_DEMO_REVISION:
        raise PublicDemoSeedError(
            f"Expected Alembic head '{EXPECTED_DEMO_REVISION}', found '{expected_head}'."
        )

    encoded = quote(sqlite_path.as_posix(), safe="/:")
    uri = f"file:{encoded}?mode=ro&uri=true"
    conn: Optional[sqlite3.Connection] = None
    try:
        conn = sqlite3.connect(uri, uri=True)
        tables = {
            str(row[0])
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
            ).fetchall()
        }
        missing = [t for t in REQUIRED_TABLES if t not in tables]
        if missing:
            raise PublicDemoSeedError(
                f"Demo database schema incomplete (missing tables: {', '.join(missing)}). "
                "Run 'alembic upgrade head' first."
            )
        rev_rows = conn.execute("SELECT version_num FROM alembic_version").fetchall()
        if len(rev_rows) != 1 or str(rev_rows[0][0]) != EXPECTED_DEMO_REVISION:
            found = rev_rows[0][0] if len(rev_rows) == 1 else f"{len(rev_rows)} rows"
            raise PublicDemoSeedError(
                f"Demo database Alembic revision '{found}' does not match '{EXPECTED_DEMO_REVISION}'."
            )
        return str(rev_rows[0][0])
    except PublicDemoSeedError:
        raise
    except sqlite3.Error as exc:
        raise PublicDemoSeedError(
            f"Failed to inspect SQLite demo database read-only ({type(exc).__name__})."
        ) from exc
    finally:
        if conn is not None:
            conn.close()


def _build_fixture_data(now: datetime) -> dict:
    departments = [
        ("Engineering & Technology", "ENG", "Aryabhata Block (Demo)", "B.Tech & M.Tech labs, workshops, and classrooms"),
        ("School of Law", "LAW", "Justice Block (Demo)", "Moot courts, legal research rooms, and seminar halls"),
        ("Dental Sciences", "DENT", "Dhanwantari Block (Demo)", "Teaching clinics and sterilization labs"),
        ("College of Physiotherapy", "PHYSIO", "Sushruta Health Block (Demo)", "Rehabilitation labs and electrotherapy OPD"),
        ("School of Basic & Applied Sciences", "SCI", "C.V. Raman Block (Demo)", "Physics, chemistry, and life science labs"),
        ("Postgraduate Center", "PG", "PG Academic Complex (Demo)", "Masters seminar rooms and simulation labs"),
        ("Doctoral Research Wing", "PHD", "Advanced Research Center (Demo)", "Research scholar workstations and CIF"),
        ("Central Campus & Shared Amenities", "CENTRAL", "University Commons (Demo)", "Library, canteens, transit, sports, and hostels"),
    ]

    # Primary 6 emails/roles intentionally match DEMO_LOGIN_ROLE_EMAILS in app.routers.auth
    users = [
        ("Aarav Demo Student", "student.engg@college.edu", "STUDENT", "ENG", None, "B.Tech CSE 3rd Year (Sample)"),
        ("Dr. Rajesh Demo Faculty", "teacher.engg@college.edu", "TEACHER", "ENG", None, "Associate Professor (Sample)"),
        ("Dr. Arvind Demo HOD", "hod.engg@college.edu", "HOD", "ENG", None, "Head of Department (Sample)"),
        ("Er. Satish Demo Supervisor", "supervisor.civil@college.edu", "SUPERVISOR", "CENTRAL", None, "Estate Supervisor (Sample)"),
        ("Suresh Demo Plumber", "plumber.suresh@college.edu", "TECHNICIAN", "CENTRAL", "PLUMBING", "Senior Plumber (Sample)"),
        ("Dean Demo Admin", "dean.admin@college.edu", "ADMIN", "CENTRAL", None, "Dean of Campus Operations (Sample)"),
        # Additional fictional supporting cast for realistic department scoping & dispatch
        ("Ananya Sample", "student.law@demo.invalid", "STUDENT", "LAW", None, "BA.LLB 4th Year (Sample)"),
        ("Rohan Sample", "student.dent@demo.invalid", "STUDENT", "DENT", None, "BDS Final Year (Sample)"),
        ("Pooja Sample", "student.physio@demo.invalid", "STUDENT", "PHYSIO", None, "BPT 3rd Year (Sample)"),
        ("Vikram Sample", "student.sci@demo.invalid", "STUDENT", "SCI", None, "M.Sc. Physics 1st Year (Sample)"),
        ("Neha Sample", "student.pg@demo.invalid", "STUDENT", "PG", None, "M.Tech Data Systems (Sample)"),
        ("Kabir Sample", "student.phd@demo.invalid", "STUDENT", "PHD", None, "Ph.D. Scholar (Sample)"),
        ("Prof. Meera Sample", "teacher.law@demo.invalid", "TEACHER", "LAW", None, "Professor of Law (Sample)"),
        ("Dr. Priya Sample", "teacher.physio@demo.invalid", "TEACHER", "PHYSIO", None, "Faculty Lead (Sample)"),
        ("Dr. Kavita Sample", "hod.law@demo.invalid", "HOD", "LAW", None, "Department Head (Sample)"),
        ("Er. Alok Sample", "supervisor.elec@demo.invalid", "SUPERVISOR", "CENTRAL", None, "Electrical Supervisor (Sample)"),
        ("Mahesh Sample Tech", "tech.electrical@demo.invalid", "TECHNICIAN", "CENTRAL", "ELECTRICAL", "Electrician (Sample)"),
        ("Ramesh Sample Tech", "tech.civil@demo.invalid", "TECHNICIAN", "CENTRAL", "CIVIL_CARPENTRY", "Carpenter (Sample)"),
        ("Vikram Sample IT", "tech.it@demo.invalid", "TECHNICIAN", "CENTRAL", "IT", "AV & Network Technician (Sample)"),
        ("Sunil Sample Sanitation", "tech.sanitation@demo.invalid", "TECHNICIAN", "CENTRAL", "SANITATION", "Sanitation Lead (Sample)"),
    ]

    # Zero image_url / resolution_proof_url values so no broken /uploads/ links exist in fresh sandboxes.
    issues = [
        {
            "title": "Computer Lab 304 Workstation #12 Power Trip",
            "description": "Sample ticket: Desktop unit shuts down under heavy compilation load; SMPS inspection requested.",
            "scope": "DEPARTMENT_ONLY", "dept": "ENG", "trade": "IT", "priority": "HIGH", "status": "RESOLVED",
            "reporter": "student.engg@college.edu", "tech": "tech.it@demo.invalid", "sup": "supervisor.civil@college.edu",
            "location": "Aryabhata Block, Lab 304", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(hours=8), "resolved_at": now - timedelta(hours=2), "closed_at": None,
            "sla_deadline": now + timedelta(hours=4), "breached": False,
            "resolution_note": "Replaced sample power supply unit and verified stable load test.",
            "rating": None, "feedback": None,
            "voters": ["student.law@demo.invalid", "student.sci@demo.invalid", "student.pg@demo.invalid"],
            "comments": [
                ("tech.it@demo.invalid", False, "Sample update: Diagnostics completed; replacement power unit fitted."),
                ("supervisor.civil@college.edu", True, "Internal sample note: Ready for requester verification sign-off."),
            ],
        },
        {
            "title": "Lecture Hall 201 Smart Projector Lamp Failure",
            "description": "Sample lecture-critical alert: Overhead projector stopped displaying during morning class.",
            "scope": "DEPARTMENT_ONLY", "dept": "ENG", "trade": "IT", "priority": "LECTURE_CRITICAL", "status": "IN_PROGRESS",
            "reporter": "teacher.engg@college.edu", "tech": "tech.it@demo.invalid", "sup": "supervisor.civil@college.edu",
            "location": "Aryabhata Block, Lecture Hall 201", "slot": "10:00 AM - 12:00 PM", "private": False, "anon": False,
            "created_at": now - timedelta(minutes=25), "resolved_at": None, "closed_at": None,
            "sla_deadline": now - timedelta(minutes=10), "breached": True,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": ["student.engg@college.edu"],
            "comments": [
                ("tech.it@demo.invalid", False, "Sample update: Spare lamp cart dispatched to Lecture Hall 201."),
            ],
        },
        {
            "title": "Central Canteen Drinking Water Cooler Overflow",
            "description": "Sample campus-wide ticket: Sensor tap near the south counter runs continuously.",
            "scope": "CAMPUS_WIDE", "dept": "CENTRAL", "trade": "PLUMBING", "priority": "HIGH", "status": "ASSIGNED",
            "reporter": "student.engg@college.edu", "tech": "plumber.suresh@college.edu", "sup": "supervisor.civil@college.edu",
            "location": "University Commons, Main Canteen", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(hours=5), "resolved_at": None, "closed_at": None,
            "sla_deadline": now + timedelta(hours=7), "breached": False,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": ["student.law@demo.invalid", "student.dent@demo.invalid", "student.physio@demo.invalid", "student.sci@demo.invalid", "student.pg@demo.invalid", "student.phd@demo.invalid"],
            "comments": [
                ("supervisor.civil@college.edu", False, "Sample dispatch: Assigned to plumbing team for valve replacement."),
            ],
        },
        {
            "title": "Engineering Faculty Lounge Printer Roller Jam",
            "description": "Sample confidential faculty room ticket: Shared laser printer jams on duplex exam handouts.",
            "scope": "FACULTY_ROOM", "dept": "ENG", "trade": "IT", "priority": "MEDIUM", "status": "SUBMITTED",
            "reporter": "teacher.engg@college.edu", "tech": None, "sup": None,
            "location": "Aryabhata Block, Faculty Room 202", "slot": "1:30 PM - 3:00 PM", "private": True, "anon": False,
            "created_at": now - timedelta(hours=3), "resolved_at": None, "closed_at": None,
            "sla_deadline": now + timedelta(hours=21), "breached": False,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": [],
            "comments": [],
        },
        {
            "title": "Engineering Wing 2nd Floor Washroom Pipe Leak",
            "description": "Sample plumbing job assigned to ground technician queue for pressure test.",
            "scope": "DEPARTMENT_ONLY", "dept": "ENG", "trade": "PLUMBING", "priority": "HIGH", "status": "IN_PROGRESS",
            "reporter": "student.engg@college.edu", "tech": "plumber.suresh@college.edu", "sup": "supervisor.civil@college.edu",
            "location": "Aryabhata Block, 2nd Floor West Corridor", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(hours=14), "resolved_at": None, "closed_at": None,
            "sla_deadline": now - timedelta(hours=2), "breached": True,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": ["student.pg@demo.invalid"],
            "comments": [
                ("plumber.suresh@college.edu", True, "Internal sample note: Shutoff valve replaced; monitoring joint pressure."),
            ],
        },
        {
            "title": "Central Library Reading Hall Fluorescent Flicker",
            "description": "Sample electrical issue: Overhead fixture flickers intermittently along reading tables.",
            "scope": "CAMPUS_WIDE", "dept": "CENTRAL", "trade": "ELECTRICAL", "priority": "MEDIUM", "status": "CLOSED",
            "reporter": "student.sci@demo.invalid", "tech": "tech.electrical@demo.invalid", "sup": "supervisor.elec@demo.invalid",
            "location": "University Commons, Library 2nd Floor", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(days=3), "resolved_at": now - timedelta(days=2, hours=18), "closed_at": now - timedelta(days=2, hours=12),
            "sla_deadline": now - timedelta(days=2), "breached": False,
            "resolution_note": "Replaced faulty LED driver and verified steady illumination.",
            "rating": 5, "feedback": "Sample feedback: Fixed promptly before evening study hours.",
            "voters": ["student.engg@college.edu", "student.law@demo.invalid", "student.pg@demo.invalid"],
            "comments": [],
        },
        {
            "title": "Moot Court Hall Wireless Mic Interference",
            "description": "Sample department issue: Collar microphone exhibits periodic audio static during sessions.",
            "scope": "DEPARTMENT_ONLY", "dept": "LAW", "trade": "IT", "priority": "MEDIUM", "status": "SUBMITTED",
            "reporter": "student.law@demo.invalid", "tech": None, "sup": None,
            "location": "Justice Block, Moot Court Hall 1", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(hours=6), "resolved_at": None, "closed_at": None,
            "sla_deadline": now + timedelta(hours=18), "breached": False,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": ["student.engg@college.edu"],
            "comments": [],
        },
        {
            "title": "Law Faculty Room Door Latch Alignment",
            "description": "Sample private faculty room maintenance request: Latch sticks occasionally when closing.",
            "scope": "FACULTY_ROOM", "dept": "LAW", "trade": "CIVIL_CARPENTRY", "priority": "LOW", "status": "ASSIGNED",
            "reporter": "teacher.law@demo.invalid", "tech": "tech.civil@demo.invalid", "sup": "supervisor.civil@college.edu",
            "location": "Justice Block, Faculty Lounge 104", "slot": "2:00 PM - 4:00 PM", "private": True, "anon": False,
            "created_at": now - timedelta(hours=10), "resolved_at": None, "closed_at": None,
            "sla_deadline": now + timedelta(hours=62), "breached": False,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": [],
            "comments": [],
        },
        {
            "title": "Dental Clinic Chair #4 Hydraulic Adjustment Lag",
            "description": "Sample clinical equipment ticket: Foot pedal responds slowly when lowering patient seat.",
            "scope": "DEPARTMENT_ONLY", "dept": "DENT", "trade": "CLINICAL_EQUIPMENT", "priority": "HIGH", "status": "ASSIGNED",
            "reporter": "student.dent@demo.invalid", "tech": None, "sup": "supervisor.civil@college.edu",
            "location": "Dhanwantari Block, Clinic Bay 4", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(hours=4), "resolved_at": None, "closed_at": None,
            "sla_deadline": now + timedelta(hours=8), "breached": False,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": [],
            "comments": [],
        },
        {
            "title": "Physiotherapy OPD Electrotherapy Cable Wear",
            "description": "Sample equipment check: Outer sleeve on demo lead wire shows wear near connector.",
            "scope": "DEPARTMENT_ONLY", "dept": "PHYSIO", "trade": "CLINICAL_EQUIPMENT", "priority": "CRITICAL", "status": "RESOLVED",
            "reporter": "teacher.physio@demo.invalid", "tech": "tech.electrical@demo.invalid", "sup": "supervisor.elec@demo.invalid",
            "location": "Sushruta Health Block, Room 104", "slot": "11:00 AM - 1:00 PM", "private": False, "anon": False,
            "created_at": now - timedelta(hours=7), "resolved_at": now - timedelta(hours=1), "closed_at": None,
            "sla_deadline": now - timedelta(hours=5), "breached": False,
            "resolution_note": "Replaced sample insulated cable assembly and completed safety continuity check.",
            "rating": None, "feedback": None,
            "voters": ["student.physio@demo.invalid"],
            "comments": [],
        },
        {
            "title": "Chemistry Lab 2 Fume Hood Alarm Inspection",
            "description": "Sample lab safety report: Airflow indicator buzzer triggered during calibration check.",
            "scope": "DEPARTMENT_ONLY", "dept": "SCI", "trade": "GENERAL", "priority": "CRITICAL", "status": "IN_PROGRESS",
            "reporter": "student.sci@demo.invalid", "tech": None, "sup": "supervisor.civil@college.edu",
            "location": "C.V. Raman Block, Lab 2", "slot": None, "private": False, "anon": True,
            "created_at": now - timedelta(hours=1), "resolved_at": None, "closed_at": None,
            "sla_deadline": now + timedelta(hours=1), "breached": False,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": ["student.engg@college.edu", "student.pg@demo.invalid"],
            "comments": [],
        },
        {
            "title": "PG Simulation Lab Desk Bench Hinge Loose",
            "description": "Sample carpentry report: Foldable side tablet hinge requires tightening.",
            "scope": "DEPARTMENT_ONLY", "dept": "PG", "trade": "CIVIL_CARPENTRY", "priority": "LOW", "status": "CLOSED",
            "reporter": "student.pg@demo.invalid", "tech": "tech.civil@demo.invalid", "sup": "supervisor.civil@college.edu",
            "location": "PG Academic Complex, Room 402", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(days=4), "resolved_at": now - timedelta(days=3), "closed_at": now - timedelta(days=2, hours=20),
            "sla_deadline": now - timedelta(days=1), "breached": False,
            "resolution_note": "Secured hinge screws and tested tablet stability.",
            "rating": 4, "feedback": "Sample feedback: Clean and sturdy repair.",
            "voters": [],
            "comments": [],
        },
        {
            "title": "Research Wing Corridor Lighting Timer Drift",
            "description": "Sample electrical schedule ticket: Evening corridor lights switch on 40 minutes late.",
            "scope": "DEPARTMENT_ONLY", "dept": "PHD", "trade": "ELECTRICAL", "priority": "LOW", "status": "SUBMITTED",
            "reporter": "student.phd@demo.invalid", "tech": None, "sup": None,
            "location": "Advanced Research Center, Ground Floor", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(hours=9), "resolved_at": None, "closed_at": None,
            "sla_deadline": now + timedelta(hours=63), "breached": False,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": [],
            "comments": [],
        },
        {
            "title": "Main Walkway Waste Segregation Bin Replacement",
            "description": "Sample sanitation ticket: Dry-waste bin lid near campus courtyard is cracked.",
            "scope": "CAMPUS_WIDE", "dept": "CENTRAL", "trade": "SANITATION", "priority": "LOW", "status": "REOPENED",
            "reporter": "student.physio@demo.invalid", "tech": "tech.sanitation@demo.invalid", "sup": "supervisor.civil@college.edu",
            "location": "University Commons, Central Walkway", "slot": None, "private": False, "anon": True,
            "created_at": now - timedelta(days=2), "resolved_at": now - timedelta(days=1), "closed_at": None,
            "sla_deadline": now + timedelta(hours=24), "breached": False,
            "resolution_note": "Temporary replacement deployed pending permanent bin delivery.",
            "rating": None, "feedback": None,
            "voters": ["student.engg@college.edu", "student.dent@demo.invalid"],
            "comments": [
                ("student.physio@demo.invalid", False, "Sample update: Lid clasp detached again during windy weather."),
            ],
        },
        {
            "title": "Engineering Block Drinking Fountain Pressure Check",
            "description": "Sample resolved plumbing ticket closed with student confirmation.",
            "scope": "DEPARTMENT_ONLY", "dept": "ENG", "trade": "PLUMBING", "priority": "MEDIUM", "status": "CLOSED",
            "reporter": "student.engg@college.edu", "tech": "plumber.suresh@college.edu", "sup": "supervisor.civil@college.edu",
            "location": "Aryabhata Block, Ground Floor Lobby", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(days=5), "resolved_at": now - timedelta(days=4, hours=12), "closed_at": now - timedelta(days=4),
            "sla_deadline": now - timedelta(days=4), "breached": False,
            "resolution_note": "Cleaned inlet aerator screen and balanced pressure regulator.",
            "rating": 5, "feedback": "Sample feedback: Water flow is back to normal.",
            "voters": ["student.pg@demo.invalid"],
            "comments": [],
        },
        {
            "title": "Campus Shuttle Stop Shelter Solar Light Outage",
            "description": "Sample campus-wide safety lighting request near south gate pickup bay.",
            "scope": "CAMPUS_WIDE", "dept": "CENTRAL", "trade": "ELECTRICAL", "priority": "HIGH", "status": "SUBMITTED",
            "reporter": "student.law@demo.invalid", "tech": None, "sup": None,
            "location": "University Commons, South Gate Shuttle Bay", "slot": None, "private": False, "anon": False,
            "created_at": now - timedelta(hours=2), "resolved_at": None, "closed_at": None,
            "sla_deadline": now + timedelta(hours=10), "breached": False,
            "resolution_note": None, "rating": None, "feedback": None,
            "voters": ["student.engg@college.edu", "student.dent@demo.invalid", "student.sci@demo.invalid", "student.phd@demo.invalid"],
            "comments": [],
        },
    ]

    suggestions = [
        {
            "title": "Install Solar Laptop Charging Benches on Central Lawn",
            "description": "Sample proposal: Weather-resistant outdoor study benches with USB-C power outlets.",
            "category": "INFRASTRUCTURE", "status": "ACCEPTED", "submitter": "student.engg@college.edu", "anon": False,
            "admin_response": "Sample response: Included in demo facilities roadmap.",
            "voters": ["student.engg@college.edu", "student.law@demo.invalid", "student.dent@demo.invalid", "student.pg@demo.invalid"],
        },
        {
            "title": "Extend Central Library Hours During Exam Weeks",
            "description": "Sample proposal: Keep 2nd-floor reading hall open until midnight with campus shuttle support.",
            "category": "ACADEMIC", "status": "IN_PROGRESS", "submitter": "student.sci@demo.invalid", "anon": False,
            "admin_response": "Sample response: Pilot staffing schedule under review.",
            "voters": ["student.engg@college.edu", "student.sci@demo.invalid", "student.phd@demo.invalid"],
        },
        {
            "title": "Add Filtered Bottle Refill Stations Near Sports Grounds",
            "description": "Sample proposal: Touchless refill points to reduce single-use plastic bottles.",
            "category": "SPORTS_RECREATION", "status": "UNDER_REVIEW", "submitter": "student.physio@demo.invalid", "anon": True,
            "admin_response": None,
            "voters": ["student.physio@demo.invalid", "student.law@demo.invalid"],
        },
        {
            "title": "Expand Healthy Breakfast Options in Main Canteen",
            "description": "Sample proposal: Add fresh fruit bowls and whole-grain meal combos.",
            "category": "CANTEEN_FOOD", "status": "UNDER_REVIEW", "submitter": "student.dent@demo.invalid", "anon": False,
            "admin_response": None,
            "voters": ["student.dent@demo.invalid", "student.pg@demo.invalid"],
        },
        {
            "title": "Upgrade Hostel Study Corridor Wi-Fi Access Points",
            "description": "Sample proposal: Add dual-band APs to reduce peak evening congestion.",
            "category": "HOSTEL", "status": "ACCEPTED", "submitter": "student.pg@demo.invalid", "anon": False,
            "admin_response": "Sample response: Hardware batch allocated for next cycle.",
            "voters": ["student.pg@demo.invalid", "student.engg@college.edu", "student.phd@demo.invalid"],
        },
        {
            "title": "Install Digital Room Status Boards Outside Seminar Halls",
            "description": "Sample proposal: Show live maintenance ticket status and room booking schedule.",
            "category": "GENERAL", "status": "DECLINED", "submitter": "student.law@demo.invalid", "anon": True,
            "admin_response": "Sample response: Deferred while evaluating existing mobile alerts.",
            "voters": ["student.law@demo.invalid"],
        },
    ]

    broadcasts = [
        {
            "title": "Demo Notice: Scheduled Water Tank Maintenance (Sample)",
            "message": "Fictional announcement: Reserve water stations will remain open during the sample maintenance window.",
            "scope": "CAMPUS_WIDE", "author": "supervisor.civil@college.edu",
            "created_at": now - timedelta(hours=3),
        },
        {
            "title": "Demo Notice: Power Substation Inspection Window (Sample)",
            "message": "Fictional announcement: Backup generators support essential lab lighting during Saturday testing.",
            "scope": "CAMPUS_WIDE", "author": "dean.admin@college.edu",
            "created_at": now - timedelta(hours=12),
        },
        {
            "title": "Demo Notice: Engineering Wing Workshop Calibration (Sample)",
            "message": "Fictional department-scoped notice visible only to Engineering, Supervisors, and Admins.",
            "scope": "ENG", "author": "dean.admin@college.edu",
            "created_at": now - timedelta(hours=18),
        },
    ]

    return {
        "departments": departments,
        "users": users,
        "issues": issues,
        "suggestions": suggestions,
        "broadcasts": broadcasts,
    }


def seed_public_demo_database(
    *,
    database_url: str,
    session_hook=None,
) -> dict:
    """
    Idempotently reconcile fictional public demo fixtures in one SQLite transaction.
    `session_hook` is an optional test-only callable invoked before commit to verify rollback.
    """
    sqlite_path = _resolve_sqlite_target(database_url)
    verified_rev = _verify_sqlite_schema_and_revision(sqlite_path)

    from app.database import _build_engine_kwargs
    from app.models.department import Department
    from app.models.interactions import BroadcastNotice, Comment, Upvote
    from app.models.issue import Issue
    from app.models.suggestion import Suggestion, SuggestionUpvote
    from app.models.user import User
    from app.services.auth_service import hash_password

    # Random unguessable per-run password hash; never hardcoded, never stored in plaintext, never logged.
    ephemeral_secret = secrets.token_urlsafe(32)
    ephemeral_hash = hash_password(ephemeral_secret)
    del ephemeral_secret

    engine_url = URL.create("sqlite", database=str(sqlite_path))
    target_engine = create_engine(engine_url, **_build_engine_kwargs("sqlite"))
    session = Session(bind=target_engine)
    stats = {
        "revision": verified_rev,
        "departments_created": 0,
        "users_created": 0,
        "issues_created": 0,
        "comments_created": 0,
        "upvotes_created": 0,
        "suggestions_created": 0,
        "suggestion_upvotes_created": 0,
        "broadcasts_created": 0,
    }

    try:
        # Re-verify Alembic revision inside write transaction
        rev_rows = session.execute(text("SELECT version_num FROM alembic_version")).fetchall()
        if len(rev_rows) != 1 or str(rev_rows[0][0]) != EXPECTED_DEMO_REVISION:
            raise PublicDemoSeedError("Alembic revision changed unexpectedly during demo seeding.")

        fixtures = _build_fixture_data(_utc_now_naive())

        # 1. Departments (keyed by uppercase code)
        dept_map: dict[str, Department] = {}
        for name, code, building, desc in fixtures["departments"]:
            existing = session.query(Department).filter(func.upper(Department.code) == code).first()
            if existing is None:
                existing = Department(name=name, code=code, building_name=building, description=desc)
                session.add(existing)
                session.flush()
                stats["departments_created"] += 1
            dept_map[code] = existing

        # 2. Users (keyed by lowercased email)
        user_map: dict[str, User] = {}
        for full_name, email, role, dept_code, trade, designation in fixtures["users"]:
            norm_email = email.strip().lower()
            existing = session.query(User).filter(func.lower(User.email) == norm_email).first()
            if existing is None:
                existing = User(
                    full_name=full_name,
                    email=norm_email,
                    hashed_password=ephemeral_hash,
                    role=role,
                    academic_department_id=dept_map[dept_code].id,
                    trade_specialty=trade,
                    designation=designation,
                )
                session.add(existing)
                session.flush()
                stats["users_created"] += 1
            user_map[norm_email] = existing

        # 3. Issues, comments, and upvotes (keyed by title / natural composites)
        for item in fixtures["issues"]:
            existing_issue = session.query(Issue).filter(Issue.title == item["title"]).first()
            if existing_issue is None:
                existing_issue = Issue(
                    title=item["title"],
                    description=item["description"],
                    scope=item["scope"],
                    academic_department_id=dept_map[item["dept"]].id,
                    service_trade=item["trade"],
                    priority=item["priority"],
                    status=item["status"],
                    reported_by_user_id=user_map[item["reporter"]].id,
                    assigned_technician_id=user_map[item["tech"]].id if item["tech"] else None,
                    supervisor_id=user_map[item["sup"]].id if item["sup"] else None,
                    location_room_or_block=item["location"],
                    teacher_availability_slot=item["slot"],
                    image_url=None,
                    resolution_proof_url=None,
                    resolution_note=item["resolution_note"],
                    upvotes_count=0,
                    is_anonymous=item["anon"],
                    is_faculty_private=item["private"],
                    sla_deadline=item["sla_deadline"],
                    is_sla_breached=item["breached"],
                    star_rating=item["rating"],
                    feedback_comment=item["feedback"],
                    created_at=item["created_at"],
                    resolved_at=item["resolved_at"],
                    closed_at=item["closed_at"],
                )
                session.add(existing_issue)
                session.flush()
                stats["issues_created"] += 1

            for author_email, is_staff_only, message in item["comments"]:
                author = user_map[author_email]
                existing_comment = (
                    session.query(Comment)
                    .filter(
                        Comment.issue_id == existing_issue.id,
                        Comment.user_id == author.id,
                        Comment.message == message,
                    )
                    .first()
                )
                if existing_comment is None:
                    session.add(
                        Comment(
                            issue_id=existing_issue.id,
                            user_id=author.id,
                            message=message,
                            is_staff_only_note=is_staff_only,
                            created_at=existing_issue.created_at + timedelta(minutes=20),
                        )
                    )
                    stats["comments_created"] += 1

            for voter_email in item["voters"]:
                voter = user_map[voter_email]
                existing_upvote = (
                    session.query(Upvote)
                    .filter(Upvote.issue_id == existing_issue.id, Upvote.user_id == voter.id)
                    .first()
                )
                if existing_upvote is None:
                    session.add(
                        Upvote(
                            issue_id=existing_issue.id,
                            user_id=voter.id,
                            created_at=existing_issue.created_at + timedelta(minutes=10),
                        )
                    )
                    stats["upvotes_created"] += 1

            session.flush()
            actual_upvotes = session.query(Upvote).filter(Upvote.issue_id == existing_issue.id).count()
            existing_issue.upvotes_count = actual_upvotes

        # 4. Suggestions and suggestion upvotes (keyed by title / natural composite)
        for item in fixtures["suggestions"]:
            existing_sugg = session.query(Suggestion).filter(Suggestion.title == item["title"]).first()
            if existing_sugg is None:
                existing_sugg = Suggestion(
                    title=item["title"],
                    description=item["description"],
                    category=item["category"],
                    submitted_by_user_id=user_map[item["submitter"]].id,
                    is_anonymous=item["anon"],
                    upvotes_count=0,
                    status=item["status"],
                    admin_response=item["admin_response"],
                )
                session.add(existing_sugg)
                session.flush()
                stats["suggestions_created"] += 1

            for voter_email in item["voters"]:
                voter = user_map[voter_email]
                existing_sv = (
                    session.query(SuggestionUpvote)
                    .filter(
                        SuggestionUpvote.suggestion_id == existing_sugg.id,
                        SuggestionUpvote.user_id == voter.id,
                    )
                    .first()
                )
                if existing_sv is None:
                    session.add(
                        SuggestionUpvote(
                            suggestion_id=existing_sugg.id,
                            user_id=voter.id,
                        )
                    )
                    stats["suggestion_upvotes_created"] += 1

            session.flush()
            actual_sv = (
                session.query(SuggestionUpvote)
                .filter(SuggestionUpvote.suggestion_id == existing_sugg.id)
                .count()
            )
            existing_sugg.upvotes_count = actual_sv

        # 5. Broadcast notices (keyed by title)
        for item in fixtures["broadcasts"]:
            existing_notice = (
                session.query(BroadcastNotice)
                .filter(BroadcastNotice.title == item["title"])
                .first()
            )
            if existing_notice is None:
                session.add(
                    BroadcastNotice(
                        title=item["title"],
                        message=item["message"],
                        scope=item["scope"],
                        is_active=True,
                        created_by_user_id=user_map[item["author"]].id,
                        created_at=item["created_at"],
                    )
                )
                stats["broadcasts_created"] += 1

        if session_hook is not None:
            session_hook(session)

        session.commit()
        return stats
    except BaseException:
        session.rollback()
        raise
    finally:
        session.close()
        target_engine.dispose()


def main() -> int:
    try:
        from app.config import (
            is_demo_mode_enabled,
            is_public_demo_mode_enabled,
            validate_public_demo_configuration,
        )
        import os

        if not is_public_demo_mode_enabled():
            raise PublicDemoSeedError(
                "PUBLIC_DEMO_MODE must be explicitly enabled to run seed_public_demo.py."
            )
        if is_demo_mode_enabled():
            raise PublicDemoSeedError(
                "CAMPUS_FIX_DEMO and PUBLIC_DEMO_MODE cannot be enabled simultaneously."
            )
        validate_public_demo_configuration()

        raw_db_url = os.getenv("DATABASE_URL") or ""
        stats = seed_public_demo_database(database_url=raw_db_url)
        print(
            "Public demo seed complete "
            f"(revision={stats['revision']}, "
            f"departments+{stats['departments_created']}, "
            f"users+{stats['users_created']}, "
            f"issues+{stats['issues_created']}, "
            f"comments+{stats['comments_created']}, "
            f"upvotes+{stats['upvotes_created']}, "
            f"suggestions+{stats['suggestions_created']}, "
            f"suggestion_upvotes+{stats['suggestion_upvotes_created']}, "
            f"broadcasts+{stats['broadcasts_created']})"
        )
        return 0
    except (PublicDemoSeedError, RuntimeError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1
    except Exception as exc:
        print(
            f"ERROR: Unexpected public demo seed failure ({type(exc).__name__}). Transaction rolled back.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    sys.exit(main())

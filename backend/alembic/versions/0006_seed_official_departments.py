"""Seed the 8 approved canonical CampusFix departments (insert-if-missing only).

Revision ID: 0006_seed_official_departments
Revises: 0005_notifications
Create Date: 2026-12-26
"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql, sqlite


revision: str = "0006_seed_official_departments"
down_revision: Union[str, Sequence[str], None] = "0005_notifications"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

departments_table = sa.table(
    "departments",
    sa.column("name", sa.String(length=100)),
    sa.column("code", sa.String(length=20)),
    sa.column("building_name", sa.String(length=100)),
    sa.column("description", sa.String(length=255)),
)

OFFICIAL_DEPARTMENTS = (
    {
        "name": "Engineering & Technology",
        "code": "ENG",
        "building_name": "Aryabhata Block (Engg Wing)",
        "description": "B.Tech & M.Tech Labs, Workshops & Classrooms",
    },
    {
        "name": "School of Law",
        "code": "LAW",
        "building_name": "Justice Block (Law Wing)",
        "description": "Moot Courts, Legal Research Labs & Seminar Halls",
    },
    {
        "name": "Dental Sciences",
        "code": "DENT",
        "building_name": "Dhanwantari Block (Dental Wing)",
        "description": "Dental Clinics, Autoclave Labs & Patient Chairs",
    },
    {
        "name": "College of Physiotherapy",
        "code": "PHYSIO",
        "building_name": "Sushruta Health Block",
        "description": "BPT & MPT Rehabilitation Gym & Electrotherapy OPD",
    },
    {
        "name": "School of Basic & Applied Sciences",
        "code": "SCI",
        "building_name": "C.V. Raman Science Block",
        "description": "B.Sc. & M.Sc. Chemistry Wet Labs, Physics Darkrooms & Bio Labs",
    },
    {
        "name": "Postgraduate (PG / Masters) Center",
        "code": "PG",
        "building_name": "PG Academic Complex",
        "description": "Masters Thesis Presentation Rooms & High-RAM Simulation Labs",
    },
    {
        "name": "Doctoral & Ph.D. Research Wing",
        "code": "PHD",
        "building_name": "Advanced Research Center (ARC)",
        "description": "24x7 Research Scholar Workstations & Central Instrumentation (CIF)",
    },
    {
        "name": "Central Campus & Shared Amenities",
        "code": "CENTRAL",
        "building_name": "University Central Campus",
        "description": "Central Library, Main Canteens, Campus Buses, Sports Grounds, Hostels",
    },
)


def build_insert_statement(dialect_name: str, row: dict):
    """Build dialect-safe insert-if-missing statement omitting explicit id."""
    if dialect_name == "postgresql":
        return (
            postgresql.insert(departments_table)
            .values(**row)
            .on_conflict_do_nothing(index_elements=["code"])
        )
    if dialect_name == "sqlite":
        return (
            sqlite.insert(departments_table)
            .values(**row)
            .on_conflict_do_nothing(index_elements=["code"])
        )
    return departments_table.insert().values(**row)


def upgrade() -> None:
    bind = op.get_bind()
    dialect_name = bind.dialect.name

    existing_rows = bind.execute(
        sa.select(sa.func.upper(departments_table.c.code))
    ).fetchall()
    existing_codes = {str(r[0]).strip().upper() for r in existing_rows if r[0] is not None}

    for dept in OFFICIAL_DEPARTMENTS:
        code_upper = dept["code"].strip().upper()
        if code_upper in existing_codes:
            continue
        bind.execute(build_insert_statement(dialect_name, dept))
        existing_codes.add(code_upper)


def downgrade() -> None:
    """Intentionally non-destructive: never delete department records on downgrade."""
    pass

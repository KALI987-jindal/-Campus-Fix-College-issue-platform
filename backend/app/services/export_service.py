"""
Pure-Python report export helpers for CampusFix (CSV & multi-page PDF 1.4).
Zero external dependencies, formula-injection safe CSV (CWE-1236), and clean
tabular PDF reports with summary statistics and Page X of Y numbering.
"""

import csv
import io
from datetime import datetime
from typing import Iterable, List, Optional

CSV_HEADERS = [
    "Issue ID",
    "Title",
    "Category",
    "Department",
    "Location",
    "Priority",
    "Status",
    "Created Date",
    "Updated Date",
    "Assigned Technician",
]

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: object) -> str:
    """Prevent spreadsheet formula injection while preserving clean display strings."""
    if value is None:
        return ""
    text = " ".join(str(value).replace("\x00", "").splitlines()).strip()
    if text and text[0] in _FORMULA_PREFIXES:
        return "'" + text
    return text


def _format_date(value: Optional[datetime], with_time: bool = False) -> str:
    if not value:
        return ""
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M" if with_time else "%Y-%m-%d")
    return str(value)[:16 if with_time else 10]


def _updated_timestamp(issue: dict) -> Optional[datetime]:
    return issue.get("closed_at") or issue.get("resolved_at") or issue.get("created_at")


def _technician_label(issue: dict, include_technician_name: bool) -> str:
    if include_technician_name:
        return issue.get("assigned_technician_name") or "Unassigned"
    return "Assigned" if issue.get("assigned_technician_id") else "Unassigned"


def generate_issues_csv(
    issues: Iterable[dict],
    include_technician_name: bool = True,
) -> str:
    """Build a UTF-8 CSV report from already-authorized, enriched issue dicts."""
    buf = io.StringIO()
    writer = csv.writer(buf, lineterminator="\r\n")
    writer.writerow(CSV_HEADERS)

    for issue in issues:
        writer.writerow(
            [
                sanitize_csv_cell(f"#{issue.get('id', '')}"),
                sanitize_csv_cell(issue.get("title", "")),
                sanitize_csv_cell(issue.get("service_trade", "")),
                sanitize_csv_cell(issue.get("academic_department_name") or "Campus"),
                sanitize_csv_cell(issue.get("location_room_or_block", "")),
                sanitize_csv_cell(issue.get("priority", "")),
                sanitize_csv_cell(issue.get("status", "")),
                sanitize_csv_cell(_format_date(issue.get("created_at"), with_time=True)),
                sanitize_csv_cell(_format_date(_updated_timestamp(issue), with_time=True)),
                sanitize_csv_cell(_technician_label(issue, include_technician_name)),
            ]
        )

    return buf.getvalue()


def _pdf_escape(text: object, max_chars: int = 0) -> str:
    """Sanitize text into a PDF 1.4 literal string using printable ASCII/Latin-1 bytes."""
    raw = " ".join(str(text if text is not None else "").replace("\x00", "").splitlines()).strip()
    cleaned = raw.encode("latin-1", "replace").decode("latin-1")
    if max_chars > 0 and len(cleaned) > max_chars:
        cleaned = cleaned[: max(1, max_chars - 3)].rstrip() + "..."
    return cleaned.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)")


def _pdf_text(x: float, y: float, size: float, text: str, font: str = "F1", color: str = "0.09 0.13 0.22") -> str:
    return f"BT /{font} {size:.1f} Tf {color} rg 1 0 0 1 {x:.1f} {y:.1f} Tm ({_pdf_escape(text)}) Tj ET"


def _build_pdf_document(page_streams: List[str], page_width: int = 792, page_height: int = 612) -> bytes:
    """Assemble valid PDF 1.4 bytes with Helvetica (F1) and Helvetica-Bold (F2)."""
    objects: List[bytes] = []

    def add_obj(body: bytes) -> int:
        objects.append(body)
        return len(objects)

    catalog_id = add_obj(b"")  # placeholder 1
    pages_id = add_obj(b"")    # placeholder 2
    font_regular_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica /Encoding /WinAnsiEncoding >>")
    font_bold_id = add_obj(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica-Bold /Encoding /WinAnsiEncoding >>")

    page_ids: List[int] = []
    for stream_text in page_streams:
        stream_bytes = stream_text.encode("latin-1", "replace")
        content_body = (
            f"<< /Length {len(stream_bytes)} >>\nstream\n".encode("latin-1")
            + stream_bytes
            + b"\nendstream"
        )
        content_id = add_obj(content_body)
        page_body = (
            f"<< /Type /Page /Parent {pages_id} 0 R "
            f"/MediaBox [0 0 {page_width} {page_height}] "
            f"/Resources << /Font << /F1 {font_regular_id} 0 R /F2 {font_bold_id} 0 R >> >> "
            f"/Contents {content_id} 0 R >>"
        ).encode("latin-1")
        page_ids.append(add_obj(page_body))

    kids = " ".join(f"{pid} 0 R" for pid in page_ids)
    objects[pages_id - 1] = f"<< /Type /Pages /Kids [{kids}] /Count {len(page_ids)} >>".encode("latin-1")
    objects[catalog_id - 1] = f"<< /Type /Catalog /Pages {pages_id} 0 R >>".encode("latin-1")

    out = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for idx, obj in enumerate(objects, start=1):
        offsets.append(len(out))
        out.extend(f"{idx} 0 obj\n".encode("latin-1"))
        out.extend(obj)
        out.extend(b"\nendobj\n")

    xref_offset = len(out)
    out.extend(f"xref\n0 {len(objects) + 1}\n".encode("latin-1"))
    out.extend(b"0000000000 65535 f \n")
    for off in offsets[1:]:
        out.extend(f"{off:010d} 00000 n \n".encode("latin-1"))

    out.extend(
        (
            f"trailer\n<< /Size {len(objects) + 1} /Root {catalog_id} 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode("latin-1")
    )
    return bytes(out)


def generate_issues_pdf(
    issues: List[dict],
    viewer_role: str,
    filters_label: str = "All permitted records",
    include_technician_name: bool = True,
) -> bytes:
    """
    Generate a landscape Letter (792x612 pt) multi-page PDF report containing:
    - Report title, generation UTC timestamp, viewer scope, and filter summary
    - Summary statistics cards
    - Paginated issue table with repeated headers and Page X of Y numbering
    """
    safe_issues = list(issues[:2000])
    total = len(safe_issues)
    resolved_closed = sum(1 for i in safe_issues if (i.get("status") or "").upper() in {"RESOLVED", "CLOSED"})
    open_count = total - resolved_closed
    breached_count = sum(1 for i in safe_issues if i.get("is_sla_breached"))
    critical_count = sum(1 for i in safe_issues if (i.get("priority") or "").upper() in {"CRITICAL", "LECTURE_CRITICAL"})

    generated_at = datetime.utcnow().strftime("%Y-%m-%d %H:%M UTC")
    page_w, page_h = 792, 612
    margin_x = 32
    table_w = page_w - (margin_x * 2)

    # Column widths sum to 728 pt
    columns = [
        ("ID", 38),
        ("Title", 162),
        ("Category", 74),
        ("Department", 86),
        ("Location", 82),
        ("Priority", 72),
        ("Status", 64),
        ("Created", 54),
        ("Technician", 96),
    ]

    def draw_table_header(cmds: List[str], y_top: float) -> float:
        cmds.append(f"0.11 0.19 0.36 rg {margin_x:.1f} {y_top - 20:.1f} {table_w:.1f} 20 re f")
        x = float(margin_x) + 4
        for label, width in columns:
            cmds.append(_pdf_text(x, y_top - 13.5, 7.5, label, font="F2", color="1 1 1"))
            x += width
        return y_top - 20

    def draw_page_banner(cmds: List[str], is_first: bool) -> float:
        if is_first:
            # Dark navy header band
            cmds.append(f"0.06 0.10 0.20 rg 0 {page_h - 68:.1f} {page_w:.1f} 68 re f")
            cmds.append(_pdf_text(margin_x, page_h - 32, 18.0, "CampusFix Issue Report", font="F2", color="1 1 1"))
            cmds.append(
                _pdf_text(
                    margin_x,
                    page_h - 50,
                    8.5,
                    f"Generated: {generated_at}  |  Role Scope: {viewer_role}  |  Filters: {filters_label[:90]}",
                    font="F1",
                    color="0.78 0.85 0.96",
                )
            )
            # Summary stats row
            box_y = page_h - 122
            box_h = 42
            gap = 10
            cards = [
                ("TOTAL ISSUES", str(total), "0.11 0.31 0.85"),
                ("OPEN QUEUE", str(open_count), "0.85 0.47 0.02"),
                ("RESOLVED / CLOSED", str(resolved_closed), "0.02 0.59 0.41"),
                ("SLA BREACHED", str(breached_count), "0.86 0.15 0.15"),
                ("CRITICAL / LECTURE", str(critical_count), "0.49 0.23 0.93"),
            ]
            card_w = (table_w - gap * (len(cards) - 1)) / len(cards)
            for idx, (label, val, accent) in enumerate(cards):
                cx = margin_x + idx * (card_w + gap)
                cmds.append(f"0.95 0.97 0.99 rg {cx:.1f} {box_y:.1f} {card_w:.1f} {box_h:.1f} re f")
                cmds.append(f"0.83 0.87 0.92 RG 0.6 w {cx:.1f} {box_y:.1f} {card_w:.1f} {box_h:.1f} re S")
                cmds.append(f"{accent} rg {cx:.1f} {box_y + box_h - 3:.1f} {card_w:.1f} 3 re f")
                cmds.append(_pdf_text(cx + 8, box_y + 25, 6.8, label, font="F2", color="0.39 0.45 0.55"))
                cmds.append(_pdf_text(cx + 8, box_y + 8, 15.0, val, font="F2", color=accent))
            return box_y - 14

        cmds.append(f"0.06 0.10 0.20 rg 0 {page_h - 36:.1f} {page_w:.1f} 36 re f")
        cmds.append(_pdf_text(margin_x, page_h - 23, 11.0, "CampusFix Issue Report (Continued)", font="F2", color="1 1 1"))
        cmds.append(_pdf_text(page_w - margin_x - 140, page_h - 23, 8.0, generated_at, font="F1", color="0.78 0.85 0.96"))
        return page_h - 50

    row_h = 18.0
    bottom_limit = 42.0
    raw_pages: List[List[str]] = []

    if total == 0:
        cmds: List[str] = []
        y = draw_page_banner(cmds, is_first=True)
        y = draw_table_header(cmds, y)
        cmds.append(f"0.98 0.99 1.00 rg {margin_x:.1f} {y - 36:.1f} {table_w:.1f} 36 re f")
        cmds.append(f"0.86 0.89 0.94 RG 0.5 w {margin_x:.1f} {y - 36:.1f} {table_w:.1f} 36 re S")
        cmds.append(_pdf_text(margin_x + 12, y - 22, 9.0, "No issues match the selected filters and access permissions.", font="F1", color="0.39 0.45 0.55"))
        raw_pages.append(cmds)
    else:
        idx = 0
        first = True
        while idx < total:
            cmds = []
            y = draw_page_banner(cmds, is_first=first)
            y = draw_table_header(cmds, y)
            first = False
            row_in_page = 0
            while idx < total and (y - row_h) >= bottom_limit:
                issue = safe_issues[idx]
                if row_in_page % 2 == 1:
                    cmds.append(f"0.96 0.97 0.99 rg {margin_x:.1f} {y - row_h:.1f} {table_w:.1f} {row_h:.1f} re f")
                cmds.append(f"0.88 0.91 0.95 RG 0.4 w {margin_x:.1f} {y - row_h:.1f} m {margin_x + table_w:.1f} {y - row_h:.1f} l S")

                vals = [
                    f"#{issue.get('id', '')}",
                    _pdf_escape(issue.get("title", ""), 34),
                    _pdf_escape(issue.get("service_trade", ""), 14),
                    _pdf_escape(issue.get("academic_department_name") or "Campus", 17),
                    _pdf_escape(issue.get("location_room_or_block", ""), 16),
                    _pdf_escape(issue.get("priority", ""), 13),
                    _pdf_escape(issue.get("status", ""), 11),
                    _format_date(issue.get("created_at")),
                    _pdf_escape(_technician_label(issue, include_technician_name), 19),
                ]
                x = float(margin_x) + 4
                for (label, width), val in zip(columns, vals):
                    # values already escaped via _pdf_escape except plain literals; avoid double escaping
                    plain_val = val.replace("\\\\", "\\").replace("\\(", "(").replace("\\)", ")")
                    cmds.append(_pdf_text(x, y - 12.2, 6.8, plain_val, font="F1", color="0.12 0.16 0.24"))
                    x += width

                y -= row_h
                row_in_page += 1
                idx += 1
            raw_pages.append(cmds)

    total_pages = len(raw_pages)
    if len(issues) > 2000:
        raw_pages[-1].append(
            _pdf_text(margin_x, 30, 7.0, f"Note: Output capped at first 2000 of {len(issues)} matching records.", font="F1", color="0.55 0.30 0.05")
        )

    final_streams: List[str] = []
    for p_num, cmds in enumerate(raw_pages, start=1):
        cmds.append(f"0.84 0.87 0.92 RG 0.5 w {margin_x:.1f} 26 m {page_w - margin_x:.1f} 26 l S")
        cmds.append(_pdf_text(margin_x, 14, 7.2, "CampusFix University Operations & Grievance Redressal Platform", font="F1", color="0.45 0.51 0.60"))
        cmds.append(_pdf_text(page_w - margin_x - 56, 14, 7.2, f"Page {p_num} of {total_pages}", font="F2", color="0.25 0.31 0.41"))
        final_streams.append("\n".join(cmds))

    return _build_pdf_document(final_streams, page_width=page_w, page_height=page_h)

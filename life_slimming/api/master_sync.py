"""Validate and preview LIFE's versioned super-master workbook.

This module intentionally contains no database write path.  A workbook must pass
this preflight before a separate, explicitly approved apply operation is added.
"""

from __future__ import annotations

import base64
import hashlib
import json
import time
from collections import Counter
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path
from zipfile import BadZipFile, ZipFile

import frappe
import requests

from life_slimming.api._runtime import script_endpoint


MAX_UPLOAD_BYTES = 5_000_000
MAX_EXPANDED_BYTES = 80_000_000
GOOGLE_SHEET_ID = "1B96w7rIMqZ6BYaPiwLcKjQ5MdeZX0mbFdzme78EM3pM"
GOOGLE_EXPORT_URL = f"https://docs.google.com/spreadsheets/d/{GOOGLE_SHEET_ID}/export?format=xlsx"
STATUS_CACHE_KEY = "life_slimming:master_sync:status"
SYNC_PROGRESS_CACHE_KEY = "life_slimming:master_sync:progress"
HEADER_ROW = 6
DATA_ROW = 7
READ_ONLY_SHEETS = {"18_LIVE_ERP_SNAPSHOT"}

# Only source sheets are accepted here. Formula-only summary and reference sheets
# are deliberately excluded from the future write pipeline.
SHEETS = {
    "04_MAIN_CATEGORY": {"key": "Main Category Code", "required": ["Main Category Code", "Main Category Name", "Status"]},
    "05_THERAPY_GROUP": {"key": "Therapy Group Code", "required": ["Therapy Group Code", "Therapy Group Name", "Status"]},
    "06_SUB_GROUP": {"key": "Sub Group Code", "required": ["Sub Group Code", "Sub Group Name", "Therapy Group Code", "Main Category Code", "Status"]},
    "07_BODY_PART": {"key": "Body Part Code", "required": ["Body Part Code", "Body Part Name", "Status"]},
    "08_SERVICE_MASTER": {"key": "Service Code (ERP Item Code)", "required": ["Service Code (ERP Item Code)", "Sub Group Code", "Body Part Code", "Billing / Booking Name (per session or unit)"]},
    "09_RULE_SET": {"key": "Rule Set Code", "required": ["Rule Set Code"]},
    "10_PACKAGE_MASTER": {"key": "Package Code (ERP Plan Code)", "required": ["Package Code (ERP Plan Code)", "Package Type", "Sub Group Code"]},
    "11_PACKAGE_LINES": {"key": "Line ID", "required": ["Line ID", "Package Code", "Service Code"]},
    "12_SERVICE_BOM": {"key": "BOM Line ID", "required": ["BOM Line ID", "Service Code", "Item Code"]},
    "13_CONSUMABLE_KIT": {"key": "Kit Code", "required": ["Kit Code", "Item Code"], "allow_duplicates": True},
    "14_MATERIAL_MASTER": {"key": "Item Code (LIFE Standard)", "required": ["Item Code (LIFE Standard)"]},
    "15_RESULT_TRACKING": {"key": "Parameter ID", "required": ["Result Template Code", "Parameter ID"]},
    "16_CARE_PROTOCOL": {"key": "Care Protocol Code", "required": ["Care Protocol Code", "Therapy Group"]},
    "17_ERP_FIELD_MAP": {"key": "Master Sheet", "required": ["Master Sheet", "ERP DocType", "ERP Fieldname", "Status"], "allow_duplicates": True},
    "18_LIVE_ERP_SNAPSHOT": {"key": "row_key", "required": ["Snapshot Row"], "snapshot_raw": True},
    "19_LEGACY_MAP": {"key": "Old / Live Name", "required": ["Source", "Old / Live Name", "New Code (Service or Package)", "Action"], "allow_duplicates": True},
}


def _clean(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _decode(content):
    if not isinstance(content, str):
        raise ValueError("Upload a base64-encoded .xlsx workbook.")
    try:
        raw = base64.b64decode(content, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("The workbook upload is not valid base64.") from exc
    if not raw or len(raw) > MAX_UPLOAD_BYTES:
        raise ValueError("Choose an Excel workbook smaller than 5 MB.")
    try:
        with ZipFile(BytesIO(raw)) as archive:
            expanded = sum(info.file_size for info in archive.infolist())
            if expanded > MAX_EXPANDED_BYTES:
                raise ValueError("The expanded workbook is too large.")
            if "xl/workbook.xml" not in archive.namelist():
                raise ValueError("Choose a valid .xlsx workbook.")
    except BadZipFile as exc:
        raise ValueError("Choose a valid .xlsx workbook.") from exc
    return raw


def _sheet_rows(sheet):
    headers = [_clean(cell.value) for cell in sheet[HEADER_ROW]]
    positions = {header: index for index, header in enumerate(headers) if header}
    rows = []
    for number, values in enumerate(sheet.iter_rows(min_row=DATA_ROW, values_only=True), DATA_ROW):
        row = {header: _clean(values[index]) for header, index in positions.items() if index < len(values)}
        if any(row.values()):
            row["_row"] = number
            rows.append(row)
    return headers, rows


def _error(errors, sheet, row, field, message):
    errors.append({"sheet": sheet, "row": row, "field": field, "message": message})


def parse_workbook(content):
    """Return a deterministic, JSON-safe validation report without ERP writes."""
    from openpyxl import load_workbook

    raw = _decode(content)
    try:
        workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    except (BadZipFile, KeyError, ValueError) as exc:
        raise ValueError("The Excel workbook could not be read.") from exc
    try:
        errors, warnings, parsed, counts = [], [], {}, {}
        for sheet_name, config in SHEETS.items():
            if sheet_name not in workbook.sheetnames:
                _error(errors, sheet_name, None, None, "Required sheet is missing.")
                continue
            if config.get("snapshot_raw"):
                rows = []
                for number, values in enumerate(workbook[sheet_name].iter_rows(values_only=True), 1):
                    cleaned = [_clean(value) for value in values]
                    if any(cleaned):
                        rows.append({"_row": number, "row_key": f"row-{number}", "values": cleaned})
                counts[sheet_name] = len(rows)
                parsed[sheet_name] = rows
                continue
            headers, rows = _sheet_rows(workbook[sheet_name])
            missing = [header for header in config["required"] if header not in headers]
            for header in missing:
                _error(errors, sheet_name, HEADER_ROW, header, "Required column is missing.")
            key = config["key"]
            keyed = [row for row in rows if row.get(key)]
            counts[sheet_name] = len(keyed)
            if not config.get("allow_duplicates"):
                duplicates = {value for value, count in Counter(row[key].casefold() for row in keyed).items() if count > 1}
                for row in keyed:
                    if row[key].casefold() in duplicates:
                        _error(errors, sheet_name, row["_row"], key, f"Duplicate key: {row[key]}")
            parsed[sheet_name] = keyed

        def keys(sheet, field):
            return {row.get(field, "").casefold() for row in parsed.get(sheet, []) if row.get(field)}

        links = [
            ("06_SUB_GROUP", "Therapy Group Code", "05_THERAPY_GROUP", "Therapy Group Code"),
            ("06_SUB_GROUP", "Main Category Code", "04_MAIN_CATEGORY", "Main Category Code"),
            ("08_SERVICE_MASTER", "Sub Group Code", "06_SUB_GROUP", "Sub Group Code"),
            ("08_SERVICE_MASTER", "Body Part Code", "07_BODY_PART", "Body Part Code"),
            ("10_PACKAGE_MASTER", "Sub Group Code", "06_SUB_GROUP", "Sub Group Code"),
            ("11_PACKAGE_LINES", "Package Code", "10_PACKAGE_MASTER", "Package Code (ERP Plan Code)"),
            ("11_PACKAGE_LINES", "Service Code", "08_SERVICE_MASTER", "Service Code (ERP Item Code)"),
            ("12_SERVICE_BOM", "Service Code", "08_SERVICE_MASTER", "Service Code (ERP Item Code)"),
            ("12_SERVICE_BOM", "Item Code", "14_MATERIAL_MASTER", "Item Code (LIFE Standard)"),
            ("13_CONSUMABLE_KIT", "Item Code", "14_MATERIAL_MASTER", "Item Code (LIFE Standard)"),
        ]
        for child_sheet, child_field, parent_sheet, parent_field in links:
            valid = keys(parent_sheet, parent_field)
            for row in parsed.get(child_sheet, []):
                value = row.get(child_field, "")
                if value and value.casefold() not in valid:
                    _error(errors, child_sheet, row["_row"], child_field, f"Unknown {parent_field}: {value}")

        version = ""
        if "02_SETTINGS" in workbook.sheetnames:
            for row in workbook["02_SETTINGS"].iter_rows(min_row=DATA_ROW, values_only=True):
                if _clean(row[0] if row else "") == "S01":
                    version = _clean(row[2] if len(row) > 2 else "")
                    break
        if not version:
            warnings.append({"sheet": "02_SETTINGS", "message": "Master Version Name (S01) was not found."})

        semantic_source = {
            sheet: [
                {key: value for key, value in row.items() if key != "_row"}
                for row in parsed.get(sheet, [])
            ]
            for sheet in SHEETS
        }
        semantic_hash = hashlib.sha256(
            json.dumps(semantic_source, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        return {
            "valid": not errors,
            "write_enabled": False,
            "sha256": semantic_hash,
            "xlsx_sha256": hashlib.sha256(raw).hexdigest(),
            "version": version,
            "counts": counts,
            "errors": errors[:500],
            "error_count": len(errors),
            "warnings": warnings,
            "source_sheets": list(SHEETS),
            "ignored_sheets": [name for name in workbook.sheetnames if name not in SHEETS],
        }
    finally:
        workbook.close()


def _cache():
    return frappe.cache()


def _remember(report):
    # Cache contains status only; workbook/client data is never retained here.
    _cache().set_value(STATUS_CACHE_KEY, report, expires_in_sec=7 * 24 * 3600)


def fetch_google_workbook():
    """Download the configured Google Sheet as XLSX with strict transport limits."""
    try:
        configured_url = frappe.conf.get("life_master_google_export_url")
    except RuntimeError:  # Allows isolated parser/transport unit tests.
        configured_url = None
    url = configured_url or GOOGLE_EXPORT_URL
    response = None
    last_error = None
    for attempt in range(3):
        try:
            response = requests.get(url, timeout=(5, 45), allow_redirects=True, stream=True)
            break
        except requests.RequestException as exc:
            last_error = exc
            if attempt < 2:
                time.sleep(attempt + 1)
    if response is None:
        raise last_error
    response.raise_for_status()
    content_type = (response.headers.get("Content-Type") or "").lower()
    if "spreadsheet" not in content_type and "octet-stream" not in content_type:
        raise ValueError("Google did not return an Excel workbook.")
    raw = bytearray()
    for chunk in response.iter_content(64 * 1024):
        raw.extend(chunk)
        if len(raw) > MAX_UPLOAD_BYTES:
            raise ValueError("The Google workbook exceeds the 5 MB sync limit.")
    return bytes(raw)


def google_write_status():
    """Return non-secret service-account readiness metadata."""
    configured = frappe.conf.get("life_master_google_credentials_path")
    path = Path(configured) if configured else None
    if not path or not path.is_file():
        return {"enabled": False, "email": "", "message": "Google Editor credentials are not configured."}
    try:
        payload = json.loads(path.read_text())
        email = payload.get("client_email", "")
        valid = payload.get("type") == "service_account" and bool(email and payload.get("private_key"))
    except (OSError, ValueError):
        valid, email = False, ""
    return {
        "enabled": valid,
        "email": email if valid else "",
        "message": "Controlled Google Sheet editing is enabled." if valid else "Google credentials are invalid.",
    }


def _google_client():
    import gspread

    readiness = google_write_status()
    if not readiness["enabled"]:
        raise ValueError(readiness["message"])
    return gspread.service_account(filename=frappe.conf.get("life_master_google_credentials_path"))


def workbook_sheet_page(raw, sheet_name, page=1, page_size=50, query=""):
    """Return a JSON-safe, paginated view of one governed source sheet."""
    from openpyxl import load_workbook

    if sheet_name not in SHEETS:
        raise ValueError("Choose one of the 16 governed master sheets.")
    try:
        page = max(1, int(page))
        page_size = min(100, max(10, int(page_size)))
    except (TypeError, ValueError) as exc:
        raise ValueError("Page and page size must be valid numbers.") from exc

    workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        config = SHEETS[sheet_name]
        if config.get("snapshot_raw"):
            values = []
            width = 0
            for number, source in enumerate(workbook[sheet_name].iter_rows(values_only=True), 1):
                cleaned = [_clean(value) for value in source]
                if any(cleaned):
                    width = max(width, len(cleaned))
                    values.append({"_row": number, **{f"Column {index + 1}": value for index, value in enumerate(cleaned)}})
            columns = [f"Column {index + 1}" for index in range(width)]
        else:
            columns, values = _sheet_rows(workbook[sheet_name])
            columns = [column for column in columns if column]

        needle = _clean(query).casefold()
        if needle:
            values = [row for row in values if any(needle in _clean(value).casefold() for key, value in row.items() if key != "_row")]
        total = len(values)
        start = (page - 1) * page_size
        rows = [{"_row": row.get("_row"), **{column: row.get(column, "") for column in columns}} for row in values[start:start + page_size]]
        return {
            "sheet": sheet_name,
            "key_field": config["key"],
            "columns": columns,
            "rows": rows,
            "page": page,
            "page_size": page_size,
            "total": total,
            "pages": max(1, (total + page_size - 1) // page_size),
            "query": _clean(query),
        }
    finally:
        workbook.close()


def check_google_sheet(queue_sync=True, queue_diff=True):
    """Scheduled read-only check. Valid changes are staged for the compare phase."""
    checked_at = datetime.now(timezone.utc).isoformat()
    try:
        raw = fetch_google_workbook()
        report = parse_workbook(base64.b64encode(raw).decode())
        previous = _cache().get_value(STATUS_CACHE_KEY) or {}
        report.update(
            checked_at=checked_at,
            source="google_sheet",
            sheet_id=GOOGLE_SHEET_ID,
            changed=previous.get("sha256") != report["sha256"],
            state="validated" if report["valid"] else "invalid",
        )
        report["synchronized"] = bool(
            report["valid"] and not getattr(frappe.flags, "in_test", False) and frappe.db.exists("LIFE Master Sync Run", {
                "source_hash": report["sha256"], "phase": "full_sync", "status": "Completed",
            })
        )
        report["sync_pending"] = bool(report["valid"] and not report["synchronized"])
        # Parsed rows are intentionally not cached. A later comparison job will
        # re-read the same fingerprint before producing or applying a diff.
        _remember(report)
        if queue_diff and report["valid"] and report["changed"] and not getattr(frappe.flags, "in_test", False):
            frappe.enqueue(
                "life_slimming.api.master_compare.generate_google_diff",
                queue="long",
                enqueue_after_commit=True,
                job_id="life-master-google-diff",
            )
        if queue_sync and report["sync_pending"] and not getattr(frappe.flags, "in_test", False):
            frappe.enqueue(
                "life_slimming.api.master_apply.synchronize_google_sheet",
                queue="long", enqueue_after_commit=True,
                job_id=f"life-master-full-sync-{report['sha256'][:12]}",
                expected_sha256=report["sha256"],
            )
        return report
    except Exception as exc:
        frappe.log_error(title="LIFE master Google Sheet check failed", message=frappe.get_traceback())
        report = {
            "checked_at": checked_at,
            "source": "google_sheet",
            "sheet_id": GOOGLE_SHEET_ID,
            "state": "fetch_failed",
            "valid": False,
            "write_enabled": False,
            "error": str(exc),
        }
        _remember(report)
        return report


@script_endpoint(allow_guest=False)
def google_status(refresh=False, **kwargs):
    """Return the last scheduled check, optionally refreshing it now."""
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError("Only System Managers can inspect master synchronization.")
    if str(refresh).lower() in {"1", "true", "yes"}:
        return check_google_sheet()
    return _cache().get_value(STATUS_CACHE_KEY) or {
        "state": "not_checked",
        "sheet_id": GOOGLE_SHEET_ID,
        "write_enabled": False,
    }


@script_endpoint(allow_guest=False, rate_count=30, rate_seconds=3600)
def dashboard_status(refresh=False, **kwargs):
    """Authenticated, read-only Master Control status and committed audit runs."""
    if frappe.session.user == "Guest":
        raise frappe.PermissionError("Sign in to view master synchronization status.")
    should_refresh = str(refresh).lower() in {"1", "true", "yes"}
    cached_status = _cache().get_value(STATUS_CACHE_KEY)
    status_report = check_google_sheet(queue_sync=False) if should_refresh or not cached_status else cached_status
    runs = frappe.get_all(
        "LIFE Master Sync Run",
        fields=["name", "phase", "status", "master_version", "source_hash", "created_count",
                "updated_count", "unchanged_count", "started_at", "completed_at", "details_json"],
        order_by="creation desc", limit_page_length=25,
    )
    scheduler = frappe.db.get_value(
        "Scheduled Job Type", {"method": "life_slimming.api.master_sync.check_google_sheet"},
        ["name", "stopped", "frequency", "cron_format", "last_execution"], as_dict=True,
    ) or {}
    progress = _cache().get_value(SYNC_PROGRESS_CACHE_KEY) or {"state": "idle"}
    if progress.get("state") == "idle":
        latest_full = next((run for run in runs if run.phase == "full_sync" and run.status == "Completed"), None)
        if latest_full:
            try:
                phase_names = json.loads(latest_full.details_json or "{}").get("phase_runs", [])
            except ValueError:
                phase_names = []
            phase_docs = {row.name: row for row in frappe.get_all(
                "LIFE Master Sync Run", filters={"name": ["in", phase_names]},
                fields=["name", "phase", "created_count", "updated_count", "unchanged_count", "started_at", "completed_at"],
                limit_page_length=20,
            )} if phase_names else {}
            labels = {"foundation": "Foundation masters", "materials": "Materials", "services": "Services and prices",
                      "dependents:packages": "Packages and package lines", "dependents:kits": "Consumable kits",
                      "dependents:results": "Result templates", "dependents:care": "Care protocols",
                      "service_bom": "Service BOM", "reference_sheets": "Reference and legacy maps"}
            phase_results = [{"key": phase_docs[name].phase, "label": labels.get(phase_docs[name].phase, phase_docs[name].phase),
                              "state": "completed", "created": phase_docs[name].created_count or 0,
                              "updated": phase_docs[name].updated_count or 0, "unchanged": phase_docs[name].unchanged_count or 0,
                              "run": name} for name in phase_names if name in phase_docs]
            progress = {"state": "completed", "fingerprint": latest_full.source_hash, "version": latest_full.master_version,
                        "percent": 100, "current_phase": "Complete", "completed_phases": len(phase_results),
                        "total_phases": len(phase_results) or 9, "phase_results": phase_results,
                        "started_at": phase_docs[phase_names[0]].started_at if phase_names and phase_names[0] in phase_docs else latest_full.started_at,
                        "completed_at": latest_full.completed_at, "run": latest_full.name}
    return {"status": status_report, "runs": runs, "scheduler": scheduler, "google_write": google_write_status(), "progress": progress}


@script_endpoint(allow_guest=False, rate_count=120, rate_seconds=3600)
def sheet_data(sheet=None, page=1, page_size=50, query="", **kwargs):
    """Read a page directly from Google Sheets for the Master Control workspace."""
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError("Only System Managers can browse governed master-sheet data.")
    try:
        result = workbook_sheet_page(fetch_google_workbook(), sheet, page, page_size, query)
    except (TypeError, ValueError) as exc:
        frappe.throw(str(exc), frappe.ValidationError)
    write_status = google_write_status()
    result.update({
        "source": "google_sheet",
        "write_enabled": bool(write_status["enabled"] and sheet not in READ_ONLY_SHEETS),
        "write_message": "This snapshot tab is intentionally read-only." if sheet in READ_ONLY_SHEETS else write_status["message"],
    })
    return result


@script_endpoint(allow_guest=False, rate_count=60, rate_seconds=3600)
def update_sheet_row(sheet=None, row=None, changes=None, expected_sha256=None, **kwargs):
    """Validate and apply an optimistic, audited-style edit to a governed Google row."""
    from openpyxl import load_workbook
    from gspread.utils import rowcol_to_a1

    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError("Only System Managers can edit governed master-sheet data.")
    if sheet not in SHEETS or sheet in READ_ONLY_SHEETS:
        frappe.throw("This sheet is not editable from Master Control.", frappe.ValidationError)
    try:
        row = int(row)
    except (TypeError, ValueError):
        frappe.throw("Choose a valid source row.", frappe.ValidationError)
    if row < DATA_ROW:
        frappe.throw("Header and instruction rows cannot be edited.", frappe.ValidationError)
    if isinstance(changes, str):
        try:
            changes = json.loads(changes)
        except ValueError:
            changes = None
    if not isinstance(changes, dict) or not changes or len(changes) > 25:
        frappe.throw("Submit between 1 and 25 changed fields.", frappe.ValidationError)

    raw = fetch_google_workbook()
    report = parse_workbook(base64.b64encode(raw).decode())
    if expected_sha256 and expected_sha256 != report["sha256"]:
        frappe.throw("The Google Sheet changed after you opened it. Refresh the row and try again.", frappe.ValidationError)

    workbook = load_workbook(BytesIO(raw))
    try:
        worksheet = workbook[sheet]
        headers = {_clean(cell.value): index for index, cell in enumerate(worksheet[HEADER_ROW], 1) if _clean(cell.value)}
        unknown = [field for field in changes if field not in headers]
        if unknown:
            frappe.throw(f"Unknown or protected columns: {', '.join(unknown)}", frappe.ValidationError)
        proposed = []
        for field, value in changes.items():
            column = headers[field]
            old_value = _clean(worksheet.cell(row, column).value)
            new_value = _clean(value)
            if old_value != new_value:
                worksheet.cell(row, column, new_value)
                proposed.append({"field": field, "column": column, "from": old_value, "to": new_value})
        if not proposed:
            return {"state": "unchanged", "sheet": sheet, "row": row, "sha256": report["sha256"]}
        candidate = BytesIO()
        workbook.save(candidate)
        validation = parse_workbook(base64.b64encode(candidate.getvalue()).decode())
        if not validation["valid"]:
            return {"state": "validation_failed", "errors": validation["errors"][:30], "error_count": validation["error_count"]}
    finally:
        workbook.close()

    google_sheet = _google_client().open_by_key(GOOGLE_SHEET_ID)
    google_tab = google_sheet.worksheet(sheet)
    google_tab.batch_update([
        {"range": rowcol_to_a1(row, item["column"]), "values": [[item["to"]]]}
        for item in proposed
    ], value_input_option="USER_ENTERED")
    frappe.enqueue(
        "life_slimming.api.master_sync.check_google_sheet", queue="long",
        enqueue_after_commit=True, job_id=f"life-master-edit-check-{int(time.time())}",
    )
    return {"state": "updated", "sheet": sheet, "row": row, "changes": proposed, "message": "Google Sheet updated; ERP synchronization was queued."}


@script_endpoint(allow_guest=False, rate_count=10, rate_seconds=3600)
def request_sync(**kwargs):
    """System Manager control-panel action: validate now and queue the guarded full sync."""
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError("Only System Managers can request a full master synchronization.")
    report = check_google_sheet()
    if not report.get("valid"):
        return {"state": "validation_failed", "error_count": report.get("error_count", 0), "errors": report.get("errors", [])[:20]}
    if report.get("synchronized"):
        return {"state": "already_synchronized", "sha256": report["sha256"]}
    return {"state": "queued", "sha256": report["sha256"], "message": "Validated full synchronization was queued."}


@script_endpoint(allow_guest=False, rate_count=20, rate_seconds=3600)
def review_changes(**kwargs):
    """Validate now and return a synchronous, read-only Sheet-versus-ERP review."""
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError("Only System Managers can review master-sheet changes.")
    status_report = check_google_sheet(queue_sync=False, queue_diff=False)
    if not status_report.get("valid"):
        return {"status": status_report, "diff": None}
    from life_slimming.api.master_compare import generate_google_diff
    return {"status": status_report, "diff": generate_google_diff()}


@script_endpoint(allow_guest=False, rate_count=20, rate_seconds=3600)
def preview(content=None, **kwargs):
    """System Manager endpoint for a write-free master workbook preflight."""
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError("Only System Managers can preview master synchronization.")
    try:
        return parse_workbook(content)
    except (TypeError, ValueError) as exc:
        frappe.throw(str(exc), frappe.ValidationError)


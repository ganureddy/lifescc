"""Transactional application of validated Google super-master phases."""

from __future__ import annotations

import base64
import hashlib
import json
from collections import Counter
from io import BytesIO

import frappe

from life_slimming.api._runtime import script_endpoint
from life_slimming.api.master_compare import _sheet_rows, _source_maps, _text
from life_slimming.api.master_compare import compare_records, _identity
from life_slimming.api.master_schema import status as schema_status
from life_slimming.api.master_sync import SYNC_PROGRESS_CACHE_KEY, fetch_google_workbook, parse_workbook


FOUNDATION_PHASE = "foundation"
SERVICE_MATERIAL_PHASE = "services_materials"
FULL_SYNC_PHASE = "full_sync"

SYNC_PHASES = [
    ("foundation", "Foundation masters"),
    ("materials", "Materials"),
    ("services", "Services and prices"),
    ("packages", "Packages and package lines"),
    ("kits", "Consumable kits"),
    ("results", "Result templates"),
    ("care", "Care protocols"),
    ("service_bom", "Service BOM"),
    ("reference_sheets", "Reference and legacy maps"),
]


def _sync_progress(**values):
    current = frappe.cache().get_value(SYNC_PROGRESS_CACHE_KEY) or {}
    current.update(values, updated_at=str(frappe.utils.now_datetime()))
    frappe.cache().set_value(SYNC_PROGRESS_CACHE_KEY, current, expires_in_sec=7 * 24 * 3600)
    return current


def _name_field(doctype):
    meta = frappe.get_meta(doctype)
    if (meta.autoname or "").startswith("field:"):
        return meta.autoname.split(":", 1)[1]
    return None


def _find(doctype, code_field, code, display_name):
    by_code = frappe.db.get_value(doctype, {code_field: code}, "name") if code_field else None
    by_name = display_name if display_name and frappe.db.exists(doctype, display_name) else None
    if by_code and by_name and by_code != by_name:
        frappe.throw(f"{doctype} conflict for {code}: code matches {by_code}, name matches {by_name}.")
    return by_code or by_name


def _upsert(doctype, code_field, code, display_name, values, version, fingerprint, direct_existing=False):
    name = _find(doctype, code_field, code, display_name)
    created = not name
    if created:
        doc = frappe.new_doc(doctype)
        naming = _name_field(doctype)
        if naming:
            doc.set(naming, display_name or code)
    else:
        doc = frappe.get_doc(doctype, name)
    values = dict(values)
    if code_field:
        values[code_field] = code
    meta = frappe.get_meta(doctype)
    if meta.has_field("custom_master_version"):
        values["custom_master_version"] = version
    if meta.has_field("custom_master_source_hash"):
        values["custom_master_source_hash"] = fingerprint
    if meta.has_field("master_version"):
        values["master_version"] = version
    if meta.has_field("source_hash"):
        values["source_hash"] = fingerprint
    changes = {field: value for field, value in values.items() if doc.get(field) != value}
    if not created and not changes:
        return "unchanged", doc.name
    if not created and direct_existing:
        frappe.db.set_value(doctype, doc.name, changes, update_modified=True)
        return "update", doc.name
    doc.update(values)
    doc.save(ignore_permissions=True)
    return ("create" if created else "update"), doc.name


def _workbook():
    from openpyxl import load_workbook

    raw = fetch_google_workbook()
    report = parse_workbook(base64.b64encode(raw).decode())
    if not report["valid"]:
        frappe.throw(f"Google master validation failed with {report['error_count']} errors.")
    return raw, report, load_workbook(BytesIO(raw), read_only=True, data_only=True)


def foundation_plan():
    """Return counts and source fingerprint; never writes ERP records."""
    raw, report, workbook = _workbook()
    try:
        categories, groups, subgroups, _, _, _, _, _ = _source_maps(workbook)
        rules = _sheet_rows(workbook, "09_RULE_SET")
        return {
            "phase": FOUNDATION_PHASE,
            "version": report["version"],
            "sha256": report["sha256"],
            "rows": {
                "main_categories": len(categories),
                "therapy_groups": len(groups),
                "sub_groups": len(subgroups),
                "rule_sets": len(rules),
            },
            "write_enabled": False,
        }
    finally:
        workbook.close()


def service_material_plan():
    """Preflight mandatory links and code/name conflicts without writes."""
    raw, report, workbook = _workbook()
    try:
        services = _sheet_rows(workbook, "08_SERVICE_MASTER")
        materials = _sheet_rows(workbook, "14_MATERIAL_MASTER")
        item_targets = frappe.get_all("Item", fields=["name", "item_code", "item_name"], limit_page_length=0)
        material_diff = compare_records(
            materials, item_targets,
            source_key="Item Code (LIFE Standard)", target_key="item_code", source_name="Material / Product Name",
            field_map=[("Item Code (LIFE Standard)", "item_code", _identity)],
        )
        service_targets = frappe.get_all(
            "Therapy Type", fields=["name", "custom_service_variant_code", "item_group"], limit_page_length=0
        )
        matched_groups = Counter(
            row.item_group for row in service_targets if row.custom_service_variant_code and row.item_group
        )
        item_groups = set(frappe.get_all("Item Group", pluck="name", limit_page_length=0))
        uoms = set(frappe.get_all("UOM", pluck="name", limit_page_length=0))
        hsn_codes = set(frappe.get_all("GST HSN Code", pluck="name", limit_page_length=0))
        required_groups = sorted({_text(row.get("Item Group")) for row in materials if _text(row.get("Item Group"))})
        required_uoms = sorted({_text(row.get("Consumption UOM")) for row in materials if _text(row.get("Consumption UOM"))})
        required_hsn = sorted({_text(row.get("HSN / SAC")) for row in services if _text(row.get("HSN / SAC"))})
        conflicts = [row for row in material_diff if row["state"] == "conflict"]
        excluded = [
            {"row": row["_row"], "key": _text(row["Item Code (LIFE Standard)"]), "reason": _text(row["Item Class"])}
            for row in materials if _text(row.get("Item Class")) == "Not a Material (voucher/session)"
        ]
        return {
            "version": report["version"],
            "sha256": report["sha256"],
            "rows": {"services": len(services), "materials": len(materials)},
            "service_item_groups_in_use": dict(matched_groups),
            "item_group_roots": frappe.get_all(
                "Item Group", filters={"is_group": 1}, fields=["name", "parent_item_group"], order_by="lft asc", limit_page_length=0
            ),
            "missing_links": {
                "item_groups": [value for value in required_groups if value not in item_groups],
                "uoms": [value for value in required_uoms if value not in uoms],
                "hsn_codes": [value for value in required_hsn if value not in hsn_codes],
            },
            "material_conflicts": conflicts,
            "excluded_non_material_rows": excluded,
            "safe_material_rows": len(materials) - len(excluded),
            "write_enabled": False,
        }
    finally:
        workbook.close()


def _ensure_link_masters(materials):
    created = []
    item_groups = sorted({_text(row.get("Item Group")) for row in materials if _text(row.get("Item Group"))})
    uoms = sorted({_text(row.get("Consumption UOM")) for row in materials if _text(row.get("Consumption UOM"))})
    for name in item_groups:
        if not frappe.db.exists("Item Group", name):
            frappe.get_doc({
                "doctype": "Item Group", "item_group_name": name,
                "parent_item_group": "All Item Groups", "is_group": 0,
            }).insert(ignore_permissions=True)
            created.append(f"Item Group:{name}")
    for name in uoms:
        if not frappe.db.exists("UOM", name):
            frappe.get_doc({"doctype": "UOM", "uom_name": name, "enabled": 1}).insert(ignore_permissions=True)
            created.append(f"UOM:{name}")
    return created


def _material_values(row, existing=False):
    material_role = "MAIN TREATMENT" if _text(row.get("Material Role")).casefold() == "main" else _text(row.get("Material Role"))
    stock_type = _text(row.get("Stock Type"))
    if stock_type == "Stationery":
        stock_type = "Non Stock"
    active = _text(row.get("Status")).casefold() == "active"
    values = {
        "item_name": _text(row.get("Material / Product Name")),
        "item_group": _text(row.get("Item Group")),
        "stock_uom": _text(row.get("Consumption UOM")),
        "disabled": 0 if active else 1,
        "is_stock_item": 1,
        "is_purchase_item": 1,
        "is_sales_item": 0,
        "valuation_rate": row.get("Rate per Consumption Unit (Rs.)") or 0,
        "standard_rate": row.get("Rate per Consumption Unit (Rs.)") or 0,
        "lead_time_days": row.get("Lead Time (Days)") or 0,
        "safety_stock": row.get("Safety / Min Level at HO") or 0,
        "custom_material_role": material_role,
        "custom_stock_type": stock_type,
        "custom_supplier_group": _text(row.get("Supplier Group")),
        "custom_units_per_issue_pack": row.get("Units per Issue Pack") or 0,
        "custom_issue_pack_to_branch": _text(row.get("Issue Pack to Branch")),
        "custom_match_confidence": "No Match" if _text(row.get("Match Confidence")).casefold() == "no match" else _text(row.get("Match Confidence")),
        "custom_store_it_action": _text(row.get("Action for Stores / IT")),
        "custom_used_in_services_count": row.get("Used in BOM Lines") or 0,
    }
    if existing:
        values.pop("stock_uom", None)
    return values


def _sync_selling_price(item_code, rate):
    """Upsert the current billing rate in ERP's configured selling price list."""
    if not item_code or rate in (None, ""):
        return "skipped"
    if not frappe.db.exists("Item", item_code):
        return "missing_item"
    price_list = frappe.db.get_default("selling_price_list") or "Standard Selling"
    filters = {"item_code": item_code, "price_list": price_list, "selling": 1}
    name = frappe.db.get_value("Item Price", filters, "name", order_by="valid_from desc, modified desc")
    numeric_rate = rate or 0
    if name:
        if frappe.db.get_value("Item Price", name, "price_list_rate") == numeric_rate:
            return "unchanged"
        frappe.db.set_value("Item Price", name, "price_list_rate", numeric_rate, update_modified=True)
        return "update"
    frappe.get_doc({
        "doctype": "Item Price", "item_code": item_code, "price_list": price_list,
        "price_list_rate": numeric_rate, "selling": 1, "currency": "INR",
        "valid_from": frappe.utils.today(),
    }).insert(ignore_permissions=True)
    return "create"


def _service_values(row, category_name, subgroup_name, body_name):
    yes = lambda value: 1 if _text(value).casefold() == "yes" else 0
    return {
        "item_code": _text(row.get("Service Code (ERP Item Code)")),
        "item_name": _text(row.get("Billing / Booking Name (per session or unit)")),
        "item_group": "Services",
        "gst_hsn_code": _text(row.get("HSN / SAC")),
        "disabled": 0 if _text(row.get("Status")).casefold() == "active" else 1,
        "is_billable": yes(row.get("Show in Billing")),
        "custom_service_name": _text(row.get("Service / Therapy Family Name")),
        "custom_package_name_full_plan": _text(row.get("Billing / Booking Name (per session or unit)")),
        "custom_sub_group": subgroup_name.get(_text(row.get("Sub Group Code")), ""),
        "custom_therapy_group": _text(row.get("Therapy Group")),
        "custom_main_category": category_name.get(_text(row.get("Main Category Code")), ""),
        "custom_body_part": body_name.get(_text(row.get("Body Part Code")), ""),
        "custom_qty_basis": _text(row.get("Qty Basis")),
        "custom_qty_per_session": row.get("Qty per Session") or 0,
        "custom_session_time_min": row.get("Session Time (Min)") or 0,
        "custom_prep_cleanup_min": row.get("Prep + Clean-up (Min)") or 0,
        "custom_total_booking_slot_min": row.get("Booking Slot (Min)") or 0,
        "custom_machine_equipment": _text(row.get("Machine / Equipment")),
        "custom_room": _text(row.get("Room")),
        "custom_staff_role": _text(row.get("Staff Role")),
        "custom_doctor_required": yes(row.get("Doctor Required")),
        "custom_consent_required": yes(row.get("Consent Form Required")),
        "custom_max_sessions_per_day": row.get("Max Sessions of This Service / Client / Day") or 0,
        "custom_parallel_allowed": yes(row.get("Can Run With Other Services in Same Visit")),
        "custom_max_body_parts_per_visit": row.get("Max Body Parts in Same Visit") or 0,
        "custom_session_gap_days": row.get("MIN Gap Between Sessions (Days)") or 0,
        "custom_max_gap_days": row.get("MAX Gap Before Drop-out Alert (Days)") or 0,
        "custom_sessions_in_package": row.get("Default Sessions in Package") or 0,
        "minimum_price": row.get("Price / Session MIN (Rs.)") or 0,
        "maximum_price": row.get("Price / Session MAX (Rs.)") or 0,
        "custom_price_per_session_min": row.get("Price / Session MIN (Rs.)") or 0,
        "custom_price_per_session_max": row.get("Price / Session MAX (Rs.)") or 0,
        "custom_package_discount_percent": row.get("Default Package Discount %") or 0,
        "custom_material_cost_per_session": row.get("Material Cost / Session (Rs.)") or 0,
        "custom_material_cost_percent_min_package": row.get("Material Cost % of MIN Price") or 0,
        "custom_deduct_stock_on": _text(row.get("Deduct Stock On")),
        "custom_deduction_mode": _text(row.get("Deduction Mode")),
        "custom_auto_stock_request_on_booking": yes(row.get("Auto Stock Request on Booking")),
        "custom_show_in_billing": yes(row.get("Show in Billing")),
        "custom_show_in_execution": yes(row.get("Show in Execution")),
        "custom_rule_set": _text(row.get("Default Rule Set")),
    }


def apply_services_materials(expected_sha256, scope="both"):
    """Apply materials and/or services in bounded, independently audited transactions."""
    if not expected_sha256:
        frappe.throw("expected_sha256 is required.")
    if not schema_status()["ready"]:
        frappe.throw("Master schema is not ready.")
    if scope not in {"materials", "services", "both"}:
        frappe.throw("scope must be materials, services or both.")
    raw, report, workbook = _workbook()
    try:
        if report["sha256"] != expected_sha256:
            frappe.throw("Google Sheet changed after approval; generate a new plan.")
        _, _, _, _, category_name, _, subgroup_name, body_name = _source_maps(workbook)
        materials = _sheet_rows(workbook, "14_MATERIAL_MASTER")
        services = _sheet_rows(workbook, "08_SERVICE_MASTER")
        real_materials = [row for row in materials if _text(row.get("Item Class")) != "Not a Material (voucher/session)"]
        link_records = _ensure_link_masters(real_materials) if scope in {"materials", "both"} else []
        phase = scope if scope != "both" else SERVICE_MATERIAL_PHASE
        run = frappe.get_doc({
            "doctype": "LIFE Master Sync Run", "master_version": report["version"],
            "source_hash": report["sha256"], "phase": phase,
            "status": "Running", "started_at": frappe.utils.now_datetime(),
        }).insert(ignore_permissions=True)
        results = []
        skipped_conflicts = []
        billing_prices = Counter()
        for row in real_materials if scope in {"materials", "both"} else []:
            code = _text(row["Item Code (LIFE Standard)"])
            display = _text(row["Material / Product Name"])
            by_code = frappe.db.get_value("Item", {"item_code": code}, "name")
            by_name = frappe.db.get_value("Item", {"item_name": display}, "name")
            if by_code and by_name and by_code != by_name:
                skipped_conflicts.append({"code": code, "name": display, "code_item": by_code, "name_item": by_name})
                continue
            results.append(_upsert(
                "Item", "item_code", code, display, _material_values(row, existing=bool(by_code or by_name)), report["version"], report["sha256"], direct_existing=True,
            ))
        for row in services if scope in {"services", "both"} else []:
            service_code = _text(row["Service Code (ERP Item Code)"])
            service_name = _text(row["Billing / Booking Name (per session or unit)"])
            existing_service = frappe.db.get_value("Therapy Type", {"custom_service_variant_code": service_code}, "name")
            if not existing_service:
                existing_service = _find("Therapy Type", "custom_service_variant_code", service_code, service_name)
                if existing_service:
                    frappe.db.set_value("Therapy Type", existing_service, "custom_service_variant_code", service_code, update_modified=False)
            service_values = _service_values(row, category_name, subgroup_name, body_name)
            if existing_service:
                service_values.pop("item_code", None)
            results.append(_upsert(
                "Therapy Type", "custom_service_variant_code", service_code, None if existing_service else service_name,
                service_values, report["version"], report["sha256"], direct_existing=True,
            ))
            billing_item_code = frappe.db.get_value("Therapy Type", {"custom_service_variant_code": service_code}, "item_code")
            billing_prices[_sync_selling_price(billing_item_code, row.get("Price / Session MIN (Rs.)"))] += 1
        counts = Counter(state for state, name in results)
        run.status = "Completed"
        run.completed_at = frappe.utils.now_datetime()
        run.created_count, run.updated_count, run.unchanged_count = counts["create"], counts["update"], counts["unchanged"]
        run.details_json = json.dumps({"records": len(results), "counts": dict(counts), "billing_prices": dict(billing_prices), "link_records_created": link_records, "skipped_conflicts": skipped_conflicts}, sort_keys=True)
        run.save(ignore_permissions=True)
        return {"run": run.name, "phase": phase, "version": report["version"], "sha256": report["sha256"], "counts": dict(counts), "billing_prices": dict(billing_prices), "link_records_created": link_records, "skipped_conflicts": skipped_conflicts}
    finally:
        workbook.close()


def _group_rows(rows, field):
    grouped = {}
    for row in rows:
        grouped.setdefault(_text(row.get(field)), []).append(row)
    return grouped


def _save_audit_run(report, phase, results, details=None):
    counts = Counter(state for state, name in results)
    run = frappe.get_doc({
        "doctype": "LIFE Master Sync Run", "master_version": report["version"],
        "source_hash": report["sha256"], "phase": phase, "status": "Completed",
        "started_at": frappe.utils.now_datetime(), "completed_at": frappe.utils.now_datetime(),
        "created_count": counts["create"], "updated_count": counts["update"],
        "unchanged_count": counts["unchanged"],
        "details_json": json.dumps({"records": len(results), "counts": dict(counts), **(details or {})}, sort_keys=True),
    }).insert(ignore_permissions=True)
    return {"run": run.name, "phase": phase, "version": report["version"], "sha256": report["sha256"], "counts": dict(counts), **(details or {})}


def apply_catalog_dependents(expected_sha256, scope="all"):
    """Apply package trees and standalone kit/result/care masters transactionally."""
    allowed = {"packages", "kits", "results", "care", "all"}
    if scope not in allowed:
        frappe.throw("scope must be packages, kits, results, care or all.")
    if not schema_status()["ready"]:
        frappe.throw("Master schema is not ready.")
    raw, report, workbook = _workbook()
    try:
        if report["sha256"] != expected_sha256:
            frappe.throw("Google Sheet changed after approval; generate a new plan.")
        _, _, _, _, category_name, _, subgroup_name, _ = _source_maps(workbook)
        results = []
        quarantined = []
        if scope in {"packages", "all"}:
            lines = _group_rows(_sheet_rows(workbook, "11_PACKAGE_LINES"), "Package Code")
            for row in _sheet_rows(workbook, "10_PACKAGE_MASTER"):
                code, title = _text(row["Package Code (ERP Plan Code)"]), _text(row["Package Name (shown in Billing)"])
                package_lines = lines.get(code, [])
                if not package_lines:
                    quarantined.append({"doctype": "Therapy Plan Template", "code": code, "name": title, "reason": "Package has no rows in 11_PACKAGE_LINES."})
                    continue
                name = _find("Therapy Plan Template", "item_code", code, title)
                created = not name
                doc = frappe.get_doc("Therapy Plan Template", name) if name else frappe.new_doc("Therapy Plan Template")
                if created:
                    doc.plan_name = title
                    doc.item_code = code
                doc.update({
                    "item_name": title, "item_group": "Services", "custom_package_type": _text(row.get("Package Type")),
                    "custom_sub_group": subgroup_name.get(_text(row.get("Sub Group Code")), ""),
                    "custom_main_category": category_name.get(_text(row.get("Main Category Code")), ""),
                    "custom_rule_set": _text(row.get("Rule Set Code")), "custom_total_validity_days": row.get("Total Validity (Days)") or 0,
                    "custom_selling_price_min": row.get("Selling Price MIN (Rs.)") or 0,
                    "custom_selling_price_max": row.get("Selling Price MAX (Rs.)") or 0,
                    "custom_master_version": report["version"], "custom_master_source_hash": report["sha256"],
                })
                first_service = (frappe.db.get_value("Therapy Type", {"custom_service_variant_code": _text(package_lines[0].get("Service Code"))}, "name")
                                 or _text(package_lines[0].get("Service (Billing Name)"))) if package_lines else ""
                if frappe.get_meta("Therapy Plan Template").has_field("gst_hsn_code") and first_service:
                    doc.gst_hsn_code = frappe.db.get_value("Therapy Type", first_service, "gst_hsn_code")
                if frappe.get_meta("Therapy Plan Template").has_field("gst_hsn_code") and not doc.gst_hsn_code:
                    quarantined.append({"doctype": "Therapy Plan Template", "code": code, "name": title, "reason": "First service has no HSN/SAC."})
                    continue
                expected = [{
                    "custom_line_id": _text(line.get("Line ID")),
                    "therapy_type": frappe.db.get_value("Therapy Type", {"custom_service_variant_code": _text(line.get("Service Code"))}, "name") or _text(line.get("Service (Billing Name)")),
                    "no_of_sessions": line.get("Sessions") or 0, "rate": line.get("Line Rate Override (Rs./Session)") or 0,
                    "custom_execution_order": line.get("Execution Order") or 0, "custom_gap_override_days": line.get("Gap Override (Days)") or 0,
                    "custom_revenue_allocation_pct": line.get("Revenue Allocation %") or 0,
                    "custom_parallel_with_line": _text(line.get("Can Run With Line (Same Visit)")),
                    "custom_mandatory": 1 if _text(line.get("Mandatory / Optional")).casefold() == "mandatory" else 0,
                } for line in package_lines]
                current = [{key: child.get(key) for key in values} for child, values in zip(doc.get("therapy_types") or [], expected)]
                changed = created or len(doc.get("therapy_types") or []) != len(expected) or current != expected or doc.has_value_changed("item_name")
                if changed:
                    doc.set("therapy_types", expected)
                    doc.save(ignore_permissions=True)
                _sync_selling_price(doc.item_code, row.get("Selling Price MIN (Rs.)"))
                results.append(("create" if created else "update" if changed else "unchanged", doc.name))
        if scope in {"kits", "all"}:
            for code, rows in _group_rows(_sheet_rows(workbook, "13_CONSUMABLE_KIT"), "Kit Code").items():
                first = rows[0]
                values = {"kit_name": _text(first.get("Kit Name")), "kit_cost": first.get("Kit Cost (Rs.)") or 0,
                          "status": _text(first.get("Status")) or "Active",
                          "items": [{"item_code": frappe.db.get_value("Item", {"item_code": _text(x.get("Item Code"))}, "name") or _text(x.get("Item Code")), "uom": _text(x.get("UOM")), "quantity": x.get("Qty per Kit") or 0,
                                     "rate": x.get("Rate / UOM (Rs.)") or 0, "line_cost": x.get("Line Cost (Rs.)") or 0} for x in rows]}
                results.append(_upsert("LIFE Consumable Kit", "kit_code", code, values["kit_name"], values, report["version"], report["sha256"]))
        if scope in {"results", "all"}:
            for code, rows in _group_rows(_sheet_rows(workbook, "15_RESULT_TRACKING"), "Result Template Code").items():
                first = rows[0]
                values = {"template_name": _text(first.get("Template Name")), "applies_to": _text(first.get("Applies To")), "status": "Active",
                          "parameters": [{"parameter_id": _text(x.get("Parameter ID")), "parameter_name": _text(x.get("Parameter / Measurement")),
                                          "unit": _text(x.get("Unit")), "measure_at": _text(x.get("Measure At")), "every_n_sessions": x.get("Every N Sessions") or 0,
                                          "therapy_session_field": _text(x.get("ERP Field (Therapy Session)")),
                                          "is_mandatory": 1 if _text(x.get("Mandatory / Optional")).casefold() == "mandatory" else 0,
                                          "expected_direction": _text(x.get("Expected Direction / Target"))} for x in rows]}
                results.append(_upsert("LIFE Result Template", "template_code", code, values["template_name"], values, report["version"], report["sha256"]))
        if scope in {"care", "all"}:
            for row in _sheet_rows(workbook, "16_CARE_PROTOCOL"):
                code = _text(row.get("Care Protocol Code"))
                values = {"therapy_group": _text(row.get("Therapy Group")), "pre_care": _text(row.get("Pre-Care (client instructions)")),
                          "procedure_checks": _text(row.get("Protocol Checks During Procedure")), "post_care": _text(row.get("Post-Care (client instructions)")),
                          "downtime_days": row.get("Downtime (Days)") or 0, "contraindications": _text(row.get("Contraindications (stop & refer)")),
                          "consent_form": _text(row.get("Consent Form")), "review_status": _text(row.get("Review Status"))}
                results.append(_upsert("LIFE Care Protocol", "protocol_code", code, code, values, report["version"], report["sha256"]))
        return _save_audit_run(report, f"dependents:{scope}", results, {"quarantined": quarantined})
    finally:
        workbook.close()


def apply_service_bom(expected_sha256):
    """Replace Sheet-owned Therapy Type BOM child rows using stable service/item codes."""
    if not schema_status()["ready"]:
        frappe.throw("Master schema is not ready.")
    raw, report, workbook = _workbook()
    try:
        if report["sha256"] != expected_sha256:
            frappe.throw("Google Sheet changed after approval; generate a new plan.")
        grouped = _group_rows(_sheet_rows(workbook, "12_SERVICE_BOM"), "Service Code")
        results, quarantined = [], []
        fields = ("custom_consumed_items_details", "custom_main_treatment_consumables", "custom_supporting_materials")
        for service_code, rows in grouped.items():
            service = frappe.db.get_value("Therapy Type", {"custom_service_variant_code": service_code}, "name")
            if not service:
                quarantined.append({"service_code": service_code, "reason": "Therapy Type not found."})
                continue
            expected = {field: [] for field in fields}
            kit_codes = []
            unresolved = []
            for row in rows:
                item_code = _text(row.get("Item Code"))
                item = frappe.db.get_value("Item", {"item_code": item_code}, "name")
                if not item:
                    unresolved.append(item_code)
                    continue
                role = _text(row.get("Material Role")).upper()
                target = "custom_main_treatment_consumables" if role == "MAIN" else "custom_supporting_materials"
                deduct = _text(row.get("Deduct Via"))
                if deduct.startswith("KIT-"):
                    kit_codes.append(deduct)
                expected[target].append({
                    "custom_bom_line_id": _text(row.get("BOM Line ID")), "item_name": item,
                    "required_quantity": row.get("Qty incl. Wastage") or 0, "custom_material_role": role,
                    "custom_uom": _text(row.get("UOM")), "custom_wastage_pct": row.get("Wastage %") or 0,
                    "custom_trigger": _text(row.get("Consumption Trigger")),
                    "custom_deduct_via": "Kit" if deduct.startswith("KIT-") else "ITEM",
                })
            if unresolved:
                quarantined.append({"service_code": service_code, "reason": "Items not found.", "item_codes": sorted(set(unresolved))})
                continue
            existing_ids = set(frappe.get_all("Consumed Items Details", filters={"parent": service, "parentfield": ["in", fields]}, pluck="custom_bom_line_id"))
            wanted_ids = {row["custom_bom_line_id"] for values in expected.values() for row in values}
            changed = existing_ids != wanted_ids
            if not changed:
                current_count = frappe.db.count("Consumed Items Details", {"parent": service, "parentfield": ["in", fields]})
                changed = current_count != sum(len(values) for values in expected.values())
            if changed:
                frappe.db.delete("Consumed Items Details", {"parent": service, "parentfield": ["in", fields]})
                for field, values in expected.items():
                    for index, values_row in enumerate(values, 1):
                        frappe.get_doc({"doctype": "Consumed Items Details", "parent": service, "parenttype": "Therapy Type",
                                        "parentfield": field, "idx": index, **values_row}).insert(ignore_permissions=True)
            if kit_codes:
                unique_kits = sorted(set(kit_codes))
                if len(unique_kits) == 1:
                    frappe.db.set_value("Therapy Type", service, "custom_supporting_kit", unique_kits[0], update_modified=False)
                else:
                    quarantined.append({"service_code": service_code, "reason": "Multiple supporting kits.", "kit_codes": unique_kits})
            results.append(("update" if changed else "unchanged", service))
        return _save_audit_run(report, "service_bom", results, {"quarantined": quarantined})
    finally:
        workbook.close()


def _mirror_key(*parts):
    value = "\x1f".join(_text(part) for part in parts)
    return hashlib.sha256(value.encode()).hexdigest()[:32]


def apply_reference_sheets(expected_sha256):
    """Mirror sheets 17-19 into dedicated, non-operational ERP records."""
    raw, report, workbook = _workbook()
    try:
        if report["sha256"] != expected_sha256:
            frappe.throw("Google Sheet changed after approval; generate a new plan.")
        results = []
        expected_names = {"LIFE ERP Field Map": set(), "LIFE Legacy Map": set(), "LIFE ERP Snapshot Row": set()}
        for row in _sheet_rows(workbook, "17_ERP_FIELD_MAP"):
            key = _mirror_key(row.get("Master Sheet"), row.get("Column"), row.get("Column Heading"))
            expected_names["LIFE ERP Field Map"].add(key)
            results.append(_upsert("LIFE ERP Field Map", "map_key", key, key, {
                "master_sheet": _text(row.get("Master Sheet")), "column_number": _text(row.get("Column")),
                "column_heading": _text(row.get("Column Heading")), "erp_doctype": _text(row.get("ERP DocType")),
                "erp_fieldname": _text(row.get("ERP Fieldname")), "status": _text(row.get("Status")),
            }, report["version"], report["sha256"]))
        for row in _sheet_rows(workbook, "19_LEGACY_MAP"):
            key = _mirror_key(row.get("Source"), row.get("Old / Live Name"), row.get("New Code (Service or Package)"), row.get("New Name"))
            expected_names["LIFE Legacy Map"].add(key)
            results.append(_upsert("LIFE Legacy Map", "map_key", key, key, {
                "source": _text(row.get("Source")), "old_live_name": _text(row.get("Old / Live Name")),
                "status_in_source": _text(row.get("Status in Source")), "erp_main_category": _text(row.get("ERP Main Category")),
                "erp_sub_group": _text(row.get("ERP Sub Group")), "old_min_offer": row.get("Old MIN / Offer (Rs.)") or 0,
                "old_max_gross": row.get("Old MAX / Gross (Rs.)") or 0, "sessions_snapshot": row.get("Sessions 06-11 Oct") or 0,
                "new_code": _text(row.get("New Code (Service or Package)")), "new_name": _text(row.get("New Name")),
                "how_matched": _text(row.get("How Matched")), "action": _text(row.get("Action")),
            }, report["version"], report["sha256"]))
        snapshot = workbook["18_LIVE_ERP_SNAPSHOT"]
        for number, values in enumerate(snapshot.iter_rows(values_only=True), 1):
            cleaned = [_text(value) for value in values]
            if not any(cleaned):
                continue
            key = f"row-{number}"
            expected_names["LIFE ERP Snapshot Row"].add(key)
            results.append(_upsert("LIFE ERP Snapshot Row", "row_key", key, key, {
                "row_number": number, "label": cleaned[0] if cleaned else "",
                "value": cleaned[1] if len(cleaned) > 1 else "", "row_json": json.dumps(cleaned, ensure_ascii=False),
            }, report["version"], report["sha256"]))
        deleted = {}
        for doctype, names in expected_names.items():
            stale = set(frappe.get_all(doctype, pluck="name", limit_page_length=0)) - names
            if stale:
                frappe.db.delete(doctype, {"name": ["in", sorted(stale)]})
            deleted[doctype] = len(stale)
        return _save_audit_run(report, "reference_sheets", results, {"deleted_stale_rows": deleted})
    finally:
        workbook.close()


def synchronize_google_sheet(expected_sha256=None):
    """Run every Sheet phase in dependency order and mark the fingerprint complete."""
    raw, report, workbook = _workbook()
    workbook.close()
    fingerprint = report["sha256"]
    if expected_sha256 and fingerprint != expected_sha256:
        frappe.throw("Google Sheet changed before automatic synchronization started.")
    completed = frappe.db.exists("LIFE Master Sync Run", {
        "source_hash": fingerprint, "phase": FULL_SYNC_PHASE, "status": "Completed",
    })
    if completed:
        _sync_progress(state="completed", fingerprint=fingerprint, percent=100, current_phase="Complete", completed_phases=len(SYNC_PHASES), total_phases=len(SYNC_PHASES), completed_at=str(frappe.utils.now_datetime()))
        return {"state": "already_synchronized", "sha256": fingerprint, "run": completed}
    phases = []
    started_at = str(frappe.utils.now_datetime())
    _sync_progress(state="running", fingerprint=fingerprint, version=report["version"], percent=0,
                   current_phase=SYNC_PHASES[0][1], completed_phases=0, total_phases=len(SYNC_PHASES),
                   started_at=started_at, completed_at=None, phase_results=[], error=None)
    try:
        operations = [
            lambda: apply_foundation(fingerprint),
            lambda: apply_services_materials(fingerprint, "materials"),
            lambda: apply_services_materials(fingerprint, "services"),
            lambda: apply_catalog_dependents(fingerprint, "packages"),
            lambda: apply_catalog_dependents(fingerprint, "kits"),
            lambda: apply_catalog_dependents(fingerprint, "results"),
            lambda: apply_catalog_dependents(fingerprint, "care"),
            lambda: apply_service_bom(fingerprint),
            lambda: apply_reference_sheets(fingerprint),
        ]
        phase_results = []
        for index, ((phase_key, phase_label), operation) in enumerate(zip(SYNC_PHASES, operations)):
            _sync_progress(state="running", current_phase=phase_label, current_phase_key=phase_key,
                           completed_phases=index, percent=round(index * 100 / len(SYNC_PHASES)),
                           phase_results=phase_results)
            result = operation()
            phases.append(result)
            counts = result.get("counts") or {}
            phase_results.append({"key": phase_key, "label": phase_label, "state": "completed",
                                  "created": counts.get("create", 0), "updated": counts.get("update", 0),
                                  "unchanged": counts.get("unchanged", 0), "run": result.get("run")})
            _sync_progress(state="running", completed_phases=index + 1,
                           percent=round((index + 1) * 100 / len(SYNC_PHASES)), phase_results=phase_results)
        totals = Counter()
        quarantined = []
        for phase in phases:
            totals.update(phase.get("counts") or {})
            quarantined.extend(phase.get("quarantined") or [])
        marker = frappe.get_doc({
            "doctype": "LIFE Master Sync Run", "master_version": report["version"],
            "source_hash": fingerprint, "phase": FULL_SYNC_PHASE, "status": "Completed",
            "started_at": frappe.utils.now_datetime(), "completed_at": frappe.utils.now_datetime(),
            "created_count": totals["create"], "updated_count": totals["update"],
            "unchanged_count": totals["unchanged"],
            "details_json": json.dumps({"phase_runs": [x.get("run") for x in phases], "counts": dict(totals),
                                        "quarantined": quarantined}, sort_keys=True),
        }).insert(ignore_permissions=True)
        _sync_progress(state="completed", current_phase="Complete", current_phase_key=None, percent=100,
                       completed_phases=len(SYNC_PHASES), total_phases=len(SYNC_PHASES),
                       phase_results=phase_results, completed_at=str(frappe.utils.now_datetime()), run=marker.name)
        return {"state": "completed", "run": marker.name, "version": report["version"],
                "sha256": fingerprint, "counts": dict(totals), "quarantined": quarantined,
                "phase_runs": [x.get("run") for x in phases]}
    except Exception as exc:
        _sync_progress(state="failed", error=str(exc), completed_at=str(frappe.utils.now_datetime()))
        frappe.log_error(title="LIFE automatic full master synchronization failed", message=frappe.get_traceback())
        raise


def apply_foundation(expected_sha256):
    """Apply one all-or-nothing hierarchy/rule-set transaction."""
    if not expected_sha256:
        frappe.throw("expected_sha256 is required.")
    readiness = schema_status()
    if not readiness["ready"]:
        frappe.throw("Master schema is not ready.")
    raw, report, workbook = _workbook()
    try:
        if report["sha256"] != expected_sha256:
            frappe.throw("Google Sheet changed after approval; generate a new plan.")
        categories, groups, subgroups, body_parts, category_name, group_name, _, _ = _source_maps(workbook)
        rules = _sheet_rows(workbook, "09_RULE_SET")
        run = frappe.get_doc({
            "doctype": "LIFE Master Sync Run",
            "master_version": report["version"],
            "source_hash": report["sha256"],
            "phase": FOUNDATION_PHASE,
            "status": "Running",
            "started_at": frappe.utils.now_datetime(),
        }).insert(ignore_permissions=True)
        results = []
        for row in categories:
            results.append(_upsert(
                "Therapy Main Category", "custom_code", _text(row["Main Category Code"]), _text(row["Main Category Name"]),
                {"custom_master_status": _text(row["Status"])}, report["version"], report["sha256"],
            ))
        for row in groups:
            results.append(_upsert(
                "Therapy Group", "custom_code", _text(row["Therapy Group Code"]), _text(row["Therapy Group Name"]),
                {
                    "custom_main_category": category_name.get(_text(row["Primary Main Category Code"]), ""),
                    "custom_master_status": _text(row["Status"]),
                }, report["version"], report["sha256"],
            ))
        for row in subgroups:
            results.append(_upsert(
                "Therapy Sub Group", "custom_code", _text(row["Sub Group Code"]), _text(row["Sub Group Name"]),
                {
                    "custom_therapy_group": group_name.get(_text(row["Therapy Group Code"]), ""),
                    "custom_main_category": category_name.get(_text(row["Main Category Code"]), ""),
                    "custom_master_status": _text(row["Status"]),
                }, report["version"], report["sha256"],
            ))
        for row in body_parts:
            body_code = _text(row["Body Part Code"])
            body_name = _text(row["Body Part Name"])
            body_by_code = frappe.db.get_value("Body Part", {"custom_code": body_code}, "name")
            results.append(_upsert(
                "Body Part", "custom_code", body_code, None if body_by_code else body_name,
                {
                    "custom_zone": _text(row.get("Zone")),
                    "custom_area_factor": row.get("Area Factor (Material Multiplier)") or 0,
                    "custom_extra_session_time": row.get("Extra Session Time (Min)") or 0,
                    "custom_same_part_rebooking_block": 1 if _text(row.get("Same Body-Part Re-booking Block")).casefold() == "yes" else 0,
                    "custom_master_status": _text(row.get("Status")),
                }, report["version"], report["sha256"],
            ))
        for row in rules:
            results.append(_upsert(
                "LIFE Package Rule Set", "rule_set_code", _text(row["Rule Set Code"]), _text(row.get("Rule Set Name")) or _text(row["Rule Set Code"]),
                {
                    "rule_set_name": _text(row.get("Rule Set Name")) or _text(row["Rule Set Code"]),
                    "applies_to": _text(row.get("Applies To")),
                    "validity_method": _text(row.get("Validity Method")),
                    "fixed_validity_days": row.get("Fixed Validity (Days)") or 0,
                    "grace_days": row.get("Grace (Days)") or 0,
                    "expiry_action": _text(row.get("On Expiry")),
                    "notify_1_days": row.get("Notify 1 (Days Before Expiry)") or 0,
                    "notify_2_days": row.get("Notify 2 (Days Before Expiry)") or 0,
                    "notify_3_days": row.get("Notify 3 (Days Before Expiry)") or 0,
                    "freeze_allowed": 1 if _text(row.get("Freeze / Pause Allowed")).casefold() == "yes" else 0,
                    "max_freeze_days": row.get("Max Freeze Days") or 0,
                    "max_freeze_times": row.get("Max Freeze Times") or 0,
                    "revalidation_allowed": 1 if _text(row.get("Revalidation Allowed")).casefold() == "yes" else 0,
                    "revalidation_fee_pct": row.get("Revalidation Fee %") or 0,
                    "revalidation_validity_days": row.get("Revalidation Validity (Days)") or 0,
                    "doctor_approval_revalidation": 1 if _text(row.get("Doctor Approval for Revalidation")).casefold() == "yes" else 0,
                    "manager_approval_revalidation": 1 if _text(row.get("Manager Approval for Revalidation")).casefold() == "yes" else 0,
                    "transfer_allowed": _text(row.get("Transfer Allowed (P2P / C2C / B2B)")),
                    "transfer_fee_pct": row.get("Transfer Fee %") or 0,
                    "cancellation_refund_allowed": 1 if _text(row.get("Cancellation / Refund Allowed")).casefold() == "yes" else 0,
                    "cancellation_fee_pct": row.get("Cancellation Fee %") or 0,
                    "notes": _text(row.get("Notes")),
                    "status": _text(row.get("Status")) or "Active",
                }, report["version"], report["sha256"],
            ))
        counts = Counter(state for state, name in results)
        run.status = "Completed"
        run.completed_at = frappe.utils.now_datetime()
        run.created_count = counts["create"]
        run.updated_count = counts["update"]
        run.unchanged_count = counts["unchanged"]
        run.details_json = json.dumps({"records": len(results), "counts": dict(counts)}, sort_keys=True)
        run.save(ignore_permissions=True)
        return {"run": run.name, "phase": FOUNDATION_PHASE, "version": report["version"], "sha256": report["sha256"], "counts": dict(counts)}
    finally:
        workbook.close()


@script_endpoint(allow_guest=False)
def foundation_preview(**kwargs):
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError
    return foundation_plan()


@script_endpoint(allow_guest=False)
def foundation_apply(expected_sha256=None, **kwargs):
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError
    return apply_foundation(expected_sha256)


@script_endpoint(allow_guest=False)
def services_materials_preview(**kwargs):
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError
    return service_material_plan()


@script_endpoint(allow_guest=False)
def services_materials_apply(expected_sha256=None, **kwargs):
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError
    return apply_services_materials(expected_sha256)


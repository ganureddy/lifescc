"""Read-only Google super-master versus ERP comparison engine."""

from __future__ import annotations

from collections import Counter, defaultdict
from io import BytesIO

import frappe

from life_slimming.api._runtime import script_endpoint
from life_slimming.api.master_sync import fetch_google_workbook


DIFF_CACHE_KEY = "life_slimming:master_sync:diff"


def target_metadata_snapshot():
    """Return field metadata needed to maintain comparison mappings."""
    doctypes = [
        "Therapy Plan Template Detail", "Consumed Items Details", "Item",
        "LIFE Consumable Kit", "LIFE Consumable Kit Item", "LIFE Result Template",
        "LIFE Result Parameter", "Nursing Checklist Template",
    ]
    result = {}
    for doctype in doctypes:
        if not frappe.db.exists("DocType", doctype):
            result[doctype] = None
            continue
        meta = frappe.get_meta(doctype, cached=False)
        result[doctype] = [
            {"fieldname": field.fieldname, "label": field.label, "fieldtype": field.fieldtype, "options": field.options}
            for field in meta.fields if field.fieldtype not in {"Section Break", "Column Break", "Tab Break", "HTML", "Button"}
        ]
    return result


def _text(value):
    if value is None:
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def _equal(left, right):
    if left in (None, "") and right in (None, ""):
        return True
    try:
        return abs(float(left) - float(right)) < 0.000001
    except (TypeError, ValueError):
        return _text(left).casefold() == _text(right).casefold()


def _sheet_rows(workbook, name):
    sheet = workbook[name]
    headers = [_text(cell.value) for cell in sheet[6]]
    positions = {header: index for index, header in enumerate(headers) if header}
    rows = []
    for number, values in enumerate(sheet.iter_rows(min_row=7, values_only=True), 7):
        row = {header: values[index] if index < len(values) else None for header, index in positions.items()}
        if any(value not in (None, "") for value in row.values()):
            row["_row"] = number
            rows.append(row)
    return rows


def compare_records(source, targets, *, source_key, target_key, source_name, field_map):
    """Compare normalized source rows with ERP rows; contains no Frappe calls."""
    code_index, name_index = defaultdict(list), defaultdict(list)
    for target in targets:
        if _text(target.get(target_key)):
            code_index[_text(target[target_key]).casefold()].append(target)
        if _text(target.get("name")):
            name_index[_text(target["name"]).casefold()].append(target)
    source_counts = Counter(_text(row.get(source_key)).casefold() for row in source if _text(row.get(source_key)))
    output = []
    for row in source:
        code = _text(row.get(source_key))
        display = _text(row.get(source_name))
        base = {"row": row["_row"], "key": code, "source_name": display}
        if not code:
            output.append({**base, "state": "invalid", "reason": "Source key is blank."})
            continue
        if source_counts[code.casefold()] > 1:
            output.append({**base, "state": "conflict", "reason": "Duplicate source key."})
            continue
        matches = code_index.get(code.casefold(), [])
        fallback = name_index.get(display.casefold(), []) if display else []
        candidates = {target["name"]: target for target in matches + fallback}
        if len(candidates) > 1:
            output.append({**base, "state": "conflict", "reason": "Code and name resolve to different ERP records.", "erp_names": sorted(candidates)})
            continue
        if not candidates:
            expected = {target: transform(row.get(header), row) for header, target, transform in field_map}
            output.append({**base, "state": "create", "expected": expected})
            continue
        target = next(iter(candidates.values()))
        changes = []
        for header, fieldname, transform in field_map:
            expected = transform(row.get(header), row)
            actual = target.get(fieldname)
            if not _equal(expected, actual):
                changes.append({"field": fieldname, "from": actual, "to": expected})
        output.append({**base, "state": "update" if changes else "unchanged", "erp_name": target["name"], "changes": changes})
    return output


def _identity(value, row):
    return _text(value)


def _number(value, row):
    return value or 0


def _active_to_disabled(value, row):
    return 0 if _text(value).casefold() == "active" else 1


def _yes(value, row):
    return 1 if _text(value).casefold() in {"yes", "true", "1", "mandatory"} else 0


def _material_role(value, row):
    return "MAIN TREATMENT" if _text(value).casefold() == "main" else _text(value)


def _aggregate(rows, key_header, name_header):
    """Collapse child-sheet rows to one parent row while retaining child count."""
    grouped = {}
    for row in rows:
        key = _text(row.get(key_header))
        if not key:
            continue
        if key not in grouped:
            grouped[key] = dict(row)
            grouped[key]["_child_count"] = 0
        grouped[key]["_child_count"] += 1
        if not grouped[key].get(name_header) and row.get(name_header):
            grouped[key][name_header] = row[name_header]
    return list(grouped.values())


def _source_maps(workbook):
    categories = _sheet_rows(workbook, "04_MAIN_CATEGORY")
    groups = _sheet_rows(workbook, "05_THERAPY_GROUP")
    subgroups = _sheet_rows(workbook, "06_SUB_GROUP")
    body_parts = _sheet_rows(workbook, "07_BODY_PART")
    category_name = {_text(row["Main Category Code"]): _text(row["Main Category Name"]) for row in categories}
    group_name = {_text(row["Therapy Group Code"]): _text(row["Therapy Group Name"]) for row in groups}
    subgroup_name = {_text(row["Sub Group Code"]): _text(row["Sub Group Name"]) for row in subgroups}
    body_name = {_text(row["Body Part Code"]): _text(row["Body Part Name"]) for row in body_parts}
    return categories, groups, subgroups, body_parts, category_name, group_name, subgroup_name, body_name


def _link(lookup, header):
    return lambda value, row: lookup.get(_text(value), "")


def _fields(doctype, requested):
    meta = frappe.get_meta(doctype)
    return [field for field in requested if field == "name" or meta.has_field(field)]


def _targets(doctype, fields):
    return frappe.get_all(doctype, fields=_fields(doctype, fields), limit_page_length=0)


def generate_google_diff():
    """Download the current sheet and produce a read-only ERP difference report."""
    from openpyxl import load_workbook
    from frappe.utils import now_datetime

    raw = fetch_google_workbook()
    workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        categories, groups, subgroups, body_parts, category_name, group_name, subgroup_name, body_name = _source_maps(workbook)
        sections = {}
        sections["main_categories"] = compare_records(
            categories,
            _targets("Therapy Main Category", ["name", "custom_code", "custom_master_status"]),
            source_key="Main Category Code", target_key="custom_code", source_name="Main Category Name",
            field_map=[
                ("Main Category Code", "custom_code", _identity),
                ("Status", "custom_master_status", _identity),
            ],
        )
        sections["therapy_groups"] = compare_records(
            groups,
            _targets("Therapy Group", ["name", "custom_code", "custom_main_category", "custom_master_status"]),
            source_key="Therapy Group Code", target_key="custom_code", source_name="Therapy Group Name",
            field_map=[
                ("Therapy Group Code", "custom_code", _identity),
                ("Primary Main Category Code", "custom_main_category", _link(category_name, "Primary Main Category Code")),
                ("Status", "custom_master_status", _identity),
            ],
        )
        sections["sub_groups"] = compare_records(
            subgroups,
            _targets("Therapy Sub Group", ["name", "custom_code", "custom_therapy_group", "custom_main_category", "custom_master_status"]),
            source_key="Sub Group Code", target_key="custom_code", source_name="Sub Group Name",
            field_map=[
                ("Sub Group Code", "custom_code", _identity),
                ("Therapy Group Code", "custom_therapy_group", _link(group_name, "Therapy Group Code")),
                ("Main Category Code", "custom_main_category", _link(category_name, "Main Category Code")),
                ("Status", "custom_master_status", _identity),
            ],
        )
        sections["body_parts"] = compare_records(
            body_parts,
            _targets("Body Part", ["name", "custom_code", "custom_zone", "custom_area_factor", "custom_extra_session_time", "custom_master_status"]),
            source_key="Body Part Code", target_key="custom_code", source_name="Body Part Name",
            field_map=[
                ("Body Part Code", "custom_code", _identity),
                ("Zone", "custom_zone", _identity),
                ("Area Factor (Material Multiplier)", "custom_area_factor", _number),
                ("Extra Session Time (Min)", "custom_extra_session_time", _number),
                ("Status", "custom_master_status", _identity),
            ],
        )
        services = _sheet_rows(workbook, "08_SERVICE_MASTER")
        sections["services"] = compare_records(
            services,
            _targets("Therapy Type", ["name", "custom_service_variant_code", "item_code", "item_name", "custom_sub_group", "custom_therapy_group", "custom_main_category", "custom_body_part", "custom_qty_basis", "custom_qty_per_session", "custom_session_time_min", "custom_prep_cleanup_min", "custom_total_booking_slot_min", "custom_doctor_required", "custom_consent_required", "custom_max_sessions_per_day", "disabled"]),
            source_key="Service Code (ERP Item Code)", target_key="custom_service_variant_code", source_name="Billing / Booking Name (per session or unit)",
            field_map=[
                ("Service Code (ERP Item Code)", "custom_service_variant_code", _identity),
                ("Service Code (ERP Item Code)", "item_code", _identity),
                ("Billing / Booking Name (per session or unit)", "item_name", _identity),
                ("Sub Group Code", "custom_sub_group", _link(subgroup_name, "Sub Group Code")),
                ("Therapy Group", "custom_therapy_group", _identity),
                ("Main Category Code", "custom_main_category", _link(category_name, "Main Category Code")),
                ("Body Part Code", "custom_body_part", _link(body_name, "Body Part Code")),
                ("Qty Basis", "custom_qty_basis", _identity),
                ("Qty per Session", "custom_qty_per_session", _number),
                ("Session Time (Min)", "custom_session_time_min", _number),
                ("Prep + Clean-up (Min)", "custom_prep_cleanup_min", _number),
                ("Booking Slot (Min)", "custom_total_booking_slot_min", _number),
                ("Doctor Required", "custom_doctor_required", lambda value, row: 1 if _text(value).casefold() == "yes" else 0),
                ("Consent Form Required", "custom_consent_required", lambda value, row: 1 if _text(value).casefold() == "yes" else 0),
                ("Max Sessions of This Service / Client / Day", "custom_max_sessions_per_day", _number),
                ("Status", "disabled", _active_to_disabled),
            ],
        )
        rules = _sheet_rows(workbook, "09_RULE_SET")
        sections["rule_sets"] = compare_records(
            rules,
            _targets("LIFE Package Rule Set", ["name", "rule_set_code", "rule_set_name", "status"]),
            source_key="Rule Set Code", target_key="rule_set_code", source_name="Rule Set Name",
            field_map=[("Rule Set Code", "rule_set_code", _identity), ("Rule Set Name", "rule_set_name", _identity), ("Status", "status", _identity)],
        )
        packages = _sheet_rows(workbook, "10_PACKAGE_MASTER")
        sections["packages"] = compare_records(
            packages,
            _targets("Therapy Plan Template", ["name", "item_code", "plan_name", "custom_package_type", "custom_sub_group", "custom_main_category", "custom_rule_set", "custom_total_validity_days", "custom_selling_price_min", "custom_selling_price_max"]),
            source_key="Package Code (ERP Plan Code)", target_key="item_code", source_name="Package Name (shown in Billing)",
            field_map=[
                ("Package Code (ERP Plan Code)", "item_code", _identity),
                ("Package Name (shown in Billing)", "plan_name", _identity),
                ("Package Type", "custom_package_type", _identity),
                ("Sub Group Code", "custom_sub_group", _link(subgroup_name, "Sub Group Code")),
                ("Main Category Code", "custom_main_category", _link(category_name, "Main Category Code")),
                ("Rule Set Code", "custom_rule_set", _identity),
                ("Total Validity (Days)", "custom_total_validity_days", _number),
                ("Selling Price MIN (Rs.)", "custom_selling_price_min", _number),
                ("Selling Price MAX (Rs.)", "custom_selling_price_max", _number),
            ],
        )
        package_lines = _sheet_rows(workbook, "11_PACKAGE_LINES")
        sections["package_lines"] = compare_records(
            package_lines,
            _targets("Therapy Plan Template Detail", ["name", "parent", "custom_line_id", "therapy_type", "no_of_sessions", "rate", "custom_execution_order", "custom_gap_override_days", "custom_revenue_allocation_pct", "custom_parallel_with_line", "custom_mandatory"]),
            source_key="Line ID", target_key="custom_line_id", source_name="Service (Billing Name)",
            field_map=[
                ("Line ID", "custom_line_id", _identity),
                ("Service (Billing Name)", "therapy_type", _identity),
                ("Sessions", "no_of_sessions", _number),
                ("Line Rate Override (Rs./Session)", "rate", _number),
                ("Execution Order", "custom_execution_order", _number),
                ("Gap Override (Days)", "custom_gap_override_days", _number),
                ("Revenue Allocation %", "custom_revenue_allocation_pct", _number),
                ("Can Run With Line (Same Visit)", "custom_parallel_with_line", _identity),
                ("Mandatory / Optional", "custom_mandatory", _yes),
            ],
        )
        # Voucher/session placeholders are reference rows, not ERP Item masters.
        # Keep the review report aligned with the apply engine, which deliberately
        # excludes these rows from material synchronization.
        materials = [
            row for row in _sheet_rows(workbook, "14_MATERIAL_MASTER")
            if _text(row.get("Item Class")) != "Not a Material (voucher/session)"
        ]
        sections["materials"] = compare_records(
            materials,
            _targets("Item", ["name", "item_code", "item_name", "stock_uom", "disabled", "is_stock_item", "lead_time_days", "safety_stock", "custom_material_role", "custom_stock_type", "custom_supplier_group", "custom_units_per_issue_pack", "custom_issue_pack_to_branch"]),
            source_key="Item Code (LIFE Standard)", target_key="item_code", source_name="Material / Product Name",
            field_map=[
                ("Item Code (LIFE Standard)", "item_code", _identity),
                ("Material / Product Name", "item_name", _identity),
                ("Consumption UOM", "stock_uom", _identity),
                ("Material Role", "custom_material_role", _material_role),
                ("Stock Type", "custom_stock_type", _identity),
                ("Supplier Group", "custom_supplier_group", _identity),
                ("Units per Issue Pack", "custom_units_per_issue_pack", _number),
                ("Issue Pack to Branch", "custom_issue_pack_to_branch", _identity),
                ("Lead Time (Days)", "lead_time_days", _number),
                ("Safety / Min Level at HO", "safety_stock", _number),
                ("Status", "disabled", _active_to_disabled),
            ],
        )
        bom = _sheet_rows(workbook, "12_SERVICE_BOM")
        sections["service_bom"] = compare_records(
            bom,
            _targets("Consumed Items Details", ["name", "parent", "parentfield", "custom_bom_line_id", "item_name", "required_quantity", "custom_material_role", "custom_uom", "custom_wastage_pct", "custom_trigger", "custom_deduct_via"]),
            source_key="BOM Line ID", target_key="custom_bom_line_id", source_name="Material Name",
            field_map=[
                ("BOM Line ID", "custom_bom_line_id", _identity),
                ("Item Code", "item_name", _identity),
                ("Qty incl. Wastage", "required_quantity", _number),
                ("Material Role", "custom_material_role", _identity),
                ("UOM", "custom_uom", _identity),
                ("Wastage %", "custom_wastage_pct", _number),
                ("Consumption Trigger", "custom_trigger", _identity),
                ("Deduct Via", "custom_deduct_via", _identity),
            ],
        )
        kit_lines = _sheet_rows(workbook, "13_CONSUMABLE_KIT")
        kits = _aggregate(kit_lines, "Kit Code", "Kit Name")
        sections["consumable_kits"] = compare_records(
            kits,
            _targets("LIFE Consumable Kit", ["name", "kit_code", "kit_name", "kit_cost", "status"]),
            source_key="Kit Code", target_key="kit_code", source_name="Kit Name",
            field_map=[
                ("Kit Code", "kit_code", _identity),
                ("Kit Name", "kit_name", _identity),
                ("Kit Cost (Rs.)", "kit_cost", _number),
                ("Status", "status", _identity),
            ],
        )
        result_rows = _sheet_rows(workbook, "15_RESULT_TRACKING")
        result_templates = _aggregate(result_rows, "Result Template Code", "Template Name")
        sections["result_templates"] = compare_records(
            result_templates,
            _targets("LIFE Result Template", ["name", "template_code", "template_name", "applies_to", "status"]),
            source_key="Result Template Code", target_key="template_code", source_name="Template Name",
            field_map=[
                ("Result Template Code", "template_code", _identity),
                ("Template Name", "template_name", _identity),
                ("Applies To", "applies_to", _identity),
            ],
        )
        care = _sheet_rows(workbook, "16_CARE_PROTOCOL")
        sections["care_protocols"] = compare_records(
            care,
            _targets("LIFE Care Protocol", ["name", "protocol_code", "therapy_group", "pre_care", "procedure_checks", "post_care", "downtime_days", "contraindications", "consent_form", "review_status"]),
            source_key="Care Protocol Code", target_key="protocol_code", source_name="Therapy Group",
            field_map=[
                ("Care Protocol Code", "protocol_code", _identity),
                ("Therapy Group", "therapy_group", _identity),
                ("Pre-Care (client instructions)", "pre_care", _identity),
                ("Protocol Checks During Procedure", "procedure_checks", _identity),
                ("Post-Care (client instructions)", "post_care", _identity),
                ("Downtime (Days)", "downtime_days", _number),
                ("Contraindications (stop & refer)", "contraindications", _identity),
                ("Consent Form", "consent_form", _identity),
                ("Review Status", "review_status", _identity),
            ],
        )
        summary = {}
        for name, rows in sections.items():
            summary[name] = dict(Counter(row["state"] for row in rows), total=len(rows))
        report = {
            "generated_at": str(now_datetime()),
            "write_enabled": False,
            "summary": summary,
            "totals": dict(Counter(row["state"] for rows in sections.values() for row in rows)),
            "details": {name: [row for row in rows if row["state"] != "unchanged"][:250] for name, rows in sections.items()},
        }
        frappe.cache().set_value(DIFF_CACHE_KEY, report, expires_in_sec=7 * 24 * 3600)
        return report
    finally:
        workbook.close()


def generate_google_diff_summary():
    report = generate_google_diff()
    return {key: report[key] for key in ("generated_at", "write_enabled", "summary", "totals")}


def cached_conflicts():
    report = frappe.cache().get_value(DIFF_CACHE_KEY) or {}
    return {
        section: [row for row in rows if row.get("state") in {"conflict", "invalid"}]
        for section, rows in (report.get("details") or {}).items()
        if any(row.get("state") in {"conflict", "invalid"} for row in rows)
    }


@script_endpoint(allow_guest=False)
def diff_status(refresh=False, **kwargs):
    if "System Manager" not in frappe.get_roles(frappe.session.user):
        raise frappe.PermissionError("Only System Managers can inspect master synchronization.")
    if str(refresh).lower() in {"1", "true", "yes"}:
        return generate_google_diff()
    return frappe.cache().get_value(DIFF_CACHE_KEY) or {"state": "not_generated", "write_enabled": False}


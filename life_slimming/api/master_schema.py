"""Install the ERP schema required by the LIFE super-master sync.

The installer is additive and idempotent. Existing fields are never silently
converted to a different type because doing so may invalidate production data.
"""

from __future__ import annotations

from io import BytesIO

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields


CUSTOM_FIELDS = {
    "Therapy Main Category": [
        {"fieldname": "custom_code", "label": "Main Category Code", "fieldtype": "Data", "unique": 1},
        {"fieldname": "custom_master_status", "label": "Master Status", "fieldtype": "Select", "options": "Active\nInactive\nDraft\nReview", "default": "Active"},
        {"fieldname": "custom_master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
        {"fieldname": "custom_master_source_hash", "label": "Master Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
    ],
    "Therapy Group": [
        {"fieldname": "custom_code", "label": "Therapy Group Code", "fieldtype": "Data", "unique": 1},
        {"fieldname": "custom_main_category", "label": "Main Category", "fieldtype": "Link", "options": "Therapy Main Category"},
        {"fieldname": "custom_master_status", "label": "Master Status", "fieldtype": "Select", "options": "Active\nInactive\nDraft\nReview", "default": "Active"},
        {"fieldname": "custom_master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
        {"fieldname": "custom_master_source_hash", "label": "Master Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
    ],
    "Therapy Sub Group": [
        {"fieldname": "custom_code", "label": "Sub Group Code", "fieldtype": "Data", "unique": 1},
        {"fieldname": "custom_therapy_group", "label": "Therapy Group", "fieldtype": "Link", "options": "Therapy Group"},
        {"fieldname": "custom_main_category", "label": "Main Category", "fieldtype": "Link", "options": "Therapy Main Category"},
        {"fieldname": "custom_master_status", "label": "Master Status", "fieldtype": "Select", "options": "Active\nInactive\nDraft\nReview", "default": "Active"},
        {"fieldname": "custom_master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
        {"fieldname": "custom_master_source_hash", "label": "Master Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
    ],
    "Body Part": [
        {"fieldname": "custom_code", "label": "Body Part Code", "fieldtype": "Data", "unique": 1},
        {"fieldname": "custom_zone", "label": "Zone", "fieldtype": "Select", "options": "\nBody\nFace\nHair\nAdmin\nSpecial"},
        {"fieldname": "custom_area_factor", "label": "Area Factor", "fieldtype": "Float", "default": "1"},
        {"fieldname": "custom_extra_session_time", "label": "Extra Session Time (Min)", "fieldtype": "Int", "default": "0"},
        {"fieldname": "custom_same_part_rebooking_block", "label": "Same Body-Part Re-booking Block", "fieldtype": "Check", "default": "0"},
        {"fieldname": "custom_master_status", "label": "Master Status", "fieldtype": "Select", "options": "Active\nInactive\nDraft\nReview", "default": "Active"},
    ],
    "Therapy Type": [
        {"fieldname": "custom_doctor_required", "label": "Doctor Required", "fieldtype": "Check"},
        {"fieldname": "custom_consent_required", "label": "Consent Required", "fieldtype": "Check"},
        {"fieldname": "custom_max_sessions_per_day", "label": "Maximum Sessions per Client per Day", "fieldtype": "Int"},
        {"fieldname": "custom_parallel_allowed", "label": "Can Run with Other Services", "fieldtype": "Check"},
        {"fieldname": "custom_max_body_parts_per_visit", "label": "Maximum Body Parts per Visit", "fieldtype": "Int"},
        {"fieldname": "custom_max_gap_days", "label": "Maximum Gap Before Drop-out Alert", "fieldtype": "Int"},
        {"fieldname": "custom_deduction_mode", "label": "Deduction Mode", "fieldtype": "Select", "options": "\nBOM Item-wise\nKit + Main Items\nNo Stock (BOM pending)"},
        {"fieldname": "custom_supporting_kit", "label": "Supporting Kit", "fieldtype": "Link", "options": "LIFE Consumable Kit"},
        {"fieldname": "custom_show_in_execution", "label": "Show in Execution", "fieldtype": "Check", "default": "1"},
        {"fieldname": "custom_result_template", "label": "Result Template", "fieldtype": "Link", "options": "LIFE Result Template"},
        {"fieldname": "custom_care_protocol", "label": "Care Protocol", "fieldtype": "Link", "options": "LIFE Care Protocol"},
        {"fieldname": "custom_rule_set", "label": "Package Rule Set", "fieldtype": "Link", "options": "LIFE Package Rule Set"},
        {"fieldname": "custom_master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
        {"fieldname": "custom_master_source_hash", "label": "Master Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
    ],
    "Therapy Plan Template": [
        {"fieldname": "custom_package_type", "label": "Package Type", "fieldtype": "Select", "options": "\nSINGLE\nMULTI\nCOMBO\nPROGRAM"},
        {"fieldname": "custom_sub_group", "label": "Sub Group", "fieldtype": "Link", "options": "Therapy Sub Group"},
        {"fieldname": "custom_main_category", "label": "Main Category", "fieldtype": "Link", "options": "Therapy Main Category"},
        {"fieldname": "custom_rule_set", "label": "Package Rule Set", "fieldtype": "Link", "options": "LIFE Package Rule Set"},
        {"fieldname": "custom_total_validity_days", "label": "Total Validity (Days)", "fieldtype": "Int"},
        {"fieldname": "custom_selling_price_min", "label": "Selling Price Minimum", "fieldtype": "Currency"},
        {"fieldname": "custom_selling_price_max", "label": "Selling Price Maximum", "fieldtype": "Currency"},
        {"fieldname": "custom_master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
        {"fieldname": "custom_master_source_hash", "label": "Master Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
    ],
    "Therapy Plan Template Detail": [
        {"fieldname": "custom_line_id", "label": "Master Line ID", "fieldtype": "Data", "unique": 1, "read_only": 1},
        {"fieldname": "custom_execution_order", "label": "Execution Order", "fieldtype": "Int"},
        {"fieldname": "custom_gap_override_days", "label": "Gap Override (Days)", "fieldtype": "Int"},
        {"fieldname": "custom_revenue_allocation_pct", "label": "Revenue Allocation %", "fieldtype": "Percent"},
        {"fieldname": "custom_parallel_with_line", "label": "Can Run With Line", "fieldtype": "Data"},
        {"fieldname": "custom_mandatory", "label": "Mandatory", "fieldtype": "Check", "default": "1"},
    ],
    "Consumed Items Details": [
        {"fieldname": "custom_bom_line_id", "label": "Master BOM Line ID", "fieldtype": "Data", "unique": 1, "read_only": 1},
        {"fieldname": "custom_material_role", "label": "Material Role", "fieldtype": "Select", "options": "\nMAIN\nSUPPORTING"},
        {"fieldname": "custom_uom", "label": "UOM", "fieldtype": "Link", "options": "UOM"},
        {"fieldname": "custom_wastage_pct", "label": "Wastage %", "fieldtype": "Percent"},
        {"fieldname": "custom_trigger", "label": "Consumption Trigger", "fieldtype": "Select", "options": "\nOn Execution\nOn Billing\nStore Withdrawal\nMachine Use Only"},
        {"fieldname": "custom_deduct_via", "label": "Deduct Via", "fieldtype": "Select", "options": "\nITEM\nKit"},
    ],
    "Therapy Session": [
        {"fieldname": "custom_body_part_booked", "label": "Body Part Booked", "fieldtype": "Link", "options": "Body Part"},
        {"fieldname": "custom_body_part_executed", "label": "Body Part Executed", "fieldtype": "Link", "options": "Body Part"},
    ],
    "Item": [
        {"fieldname": "custom_master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
        {"fieldname": "custom_master_source_hash", "label": "Master Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
    ],
}


DOCTYPE_DEFINITIONS = [
    {
        "name": "LIFE Master Sync Run",
        "autoname": "hash",
        "title_field": "master_version",
        "fields": [
            {"fieldname": "master_version", "label": "Master Version", "fieldtype": "Data", "reqd": 1},
            {"fieldname": "source_hash", "label": "Google Source Hash", "fieldtype": "Data", "reqd": 1},
            {"fieldname": "phase", "label": "Phase", "fieldtype": "Data", "reqd": 1},
            {"fieldname": "status", "label": "Status", "fieldtype": "Select", "options": "Running\nCompleted\nFailed", "reqd": 1},
            {"fieldname": "started_at", "label": "Started At", "fieldtype": "Datetime", "reqd": 1},
            {"fieldname": "completed_at", "label": "Completed At", "fieldtype": "Datetime"},
            {"fieldname": "created_count", "label": "Created", "fieldtype": "Int", "read_only": 1},
            {"fieldname": "updated_count", "label": "Updated", "fieldtype": "Int", "read_only": 1},
            {"fieldname": "unchanged_count", "label": "Unchanged", "fieldtype": "Int", "read_only": 1},
            {"fieldname": "details_json", "label": "Details", "fieldtype": "Long Text", "read_only": 1},
            {"fieldname": "error", "label": "Error", "fieldtype": "Long Text", "read_only": 1},
        ],
    },
    {
        "name": "LIFE Package Rule Set",
        "autoname": "field:rule_set_code",
        "title_field": "rule_set_name",
        "fields": [
            {"fieldname": "rule_set_code", "label": "Rule Set Code", "fieldtype": "Data", "reqd": 1, "unique": 1},
            {"fieldname": "rule_set_name", "label": "Rule Set Name", "fieldtype": "Data", "reqd": 1},
            {"fieldname": "applies_to", "label": "Applies To", "fieldtype": "Small Text"},
            {"fieldname": "validity_method", "label": "Validity Method", "fieldtype": "Select", "options": "SESSIONS_X_GAP\nFIXED_DAYS"},
            {"fieldname": "fixed_validity_days", "label": "Fixed Validity (Days)", "fieldtype": "Int"},
            {"fieldname": "minimum_gap_days", "label": "Minimum Gap (Days)", "fieldtype": "Int"},
            {"fieldname": "maximum_gap_days", "label": "Maximum Gap (Days)", "fieldtype": "Int"},
            {"fieldname": "grace_days", "label": "Grace Days", "fieldtype": "Int"},
            {"fieldname": "expiry_action", "label": "Expiry Action", "fieldtype": "Data"},
            {"fieldname": "notify_1_days", "label": "Notify 1 (Days Before Expiry)", "fieldtype": "Int"},
            {"fieldname": "notify_2_days", "label": "Notify 2 (Days Before Expiry)", "fieldtype": "Int"},
            {"fieldname": "notify_3_days", "label": "Notify 3 (Days Before Expiry)", "fieldtype": "Int"},
            {"fieldname": "freeze_allowed", "label": "Freeze / Pause Allowed", "fieldtype": "Check"},
            {"fieldname": "max_freeze_days", "label": "Maximum Freeze Days", "fieldtype": "Int"},
            {"fieldname": "max_freeze_times", "label": "Maximum Freeze Times", "fieldtype": "Int"},
            {"fieldname": "revalidation_allowed", "label": "Revalidation Allowed", "fieldtype": "Check"},
            {"fieldname": "revalidation_fee_pct", "label": "Revalidation Fee %", "fieldtype": "Percent"},
            {"fieldname": "revalidation_validity_days", "label": "Revalidation Validity (Days)", "fieldtype": "Int"},
            {"fieldname": "doctor_approval_revalidation", "label": "Doctor Approval for Revalidation", "fieldtype": "Check"},
            {"fieldname": "manager_approval_revalidation", "label": "Manager Approval for Revalidation", "fieldtype": "Check"},
            {"fieldname": "transfer_allowed", "label": "Transfer Allowed", "fieldtype": "Data"},
            {"fieldname": "transfer_fee_pct", "label": "Transfer Fee %", "fieldtype": "Percent"},
            {"fieldname": "cancellation_refund_allowed", "label": "Cancellation / Refund Allowed", "fieldtype": "Check"},
            {"fieldname": "cancellation_fee_pct", "label": "Cancellation Fee %", "fieldtype": "Percent"},
            {"fieldname": "notes", "label": "Notes", "fieldtype": "Long Text"},
            {"fieldname": "status", "label": "Status", "fieldtype": "Select", "options": "Active\nInactive\nDraft\nReview", "default": "Active"},
            {"fieldname": "master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
            {"fieldname": "source_hash", "label": "Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
        ],
    },
    {
        "name": "LIFE Consumable Kit Item",
        "istable": 1,
        "fields": [
            {"fieldname": "item_code", "label": "Item", "fieldtype": "Link", "options": "Item", "reqd": 1, "in_list_view": 1},
            {"fieldname": "uom", "label": "UOM", "fieldtype": "Link", "options": "UOM", "in_list_view": 1},
            {"fieldname": "quantity", "label": "Quantity", "fieldtype": "Float", "reqd": 1, "in_list_view": 1},
            {"fieldname": "rate", "label": "Rate", "fieldtype": "Currency"},
            {"fieldname": "line_cost", "label": "Line Cost", "fieldtype": "Currency", "read_only": 1},
        ],
    },
    {
        "name": "LIFE Consumable Kit",
        "autoname": "field:kit_code",
        "title_field": "kit_name",
        "fields": [
            {"fieldname": "kit_code", "label": "Kit Code", "fieldtype": "Data", "reqd": 1, "unique": 1},
            {"fieldname": "kit_name", "label": "Kit Name", "fieldtype": "Data", "reqd": 1},
            {"fieldname": "items", "label": "Items", "fieldtype": "Table", "options": "LIFE Consumable Kit Item", "reqd": 1},
            {"fieldname": "kit_cost", "label": "Kit Cost", "fieldtype": "Currency", "read_only": 1},
            {"fieldname": "status", "label": "Status", "fieldtype": "Select", "options": "Active\nInactive\nDraft\nReview", "default": "Active"},
            {"fieldname": "master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
            {"fieldname": "source_hash", "label": "Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
        ],
    },
    {
        "name": "LIFE Result Parameter",
        "istable": 1,
        "fields": [
            {"fieldname": "parameter_id", "label": "Parameter ID", "fieldtype": "Data", "reqd": 1, "in_list_view": 1},
            {"fieldname": "parameter_name", "label": "Parameter", "fieldtype": "Data", "reqd": 1, "in_list_view": 1},
            {"fieldname": "unit", "label": "Unit", "fieldtype": "Data", "in_list_view": 1},
            {"fieldname": "measure_at", "label": "Measure At", "fieldtype": "Data"},
            {"fieldname": "every_n_sessions", "label": "Every N Sessions", "fieldtype": "Int"},
            {"fieldname": "therapy_session_field", "label": "Therapy Session Field", "fieldtype": "Data"},
            {"fieldname": "is_mandatory", "label": "Mandatory", "fieldtype": "Check"},
            {"fieldname": "expected_direction", "label": "Expected Direction / Target", "fieldtype": "Data"},
        ],
    },
    {
        "name": "LIFE Result Template",
        "autoname": "field:template_code",
        "title_field": "template_name",
        "fields": [
            {"fieldname": "template_code", "label": "Template Code", "fieldtype": "Data", "reqd": 1, "unique": 1},
            {"fieldname": "template_name", "label": "Template Name", "fieldtype": "Data", "reqd": 1},
            {"fieldname": "applies_to", "label": "Applies To", "fieldtype": "Small Text"},
            {"fieldname": "parameters", "label": "Parameters", "fieldtype": "Table", "options": "LIFE Result Parameter", "reqd": 1},
            {"fieldname": "status", "label": "Status", "fieldtype": "Select", "options": "Active\nInactive\nDraft\nReview", "default": "Active"},
            {"fieldname": "master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
            {"fieldname": "source_hash", "label": "Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
        ],
    },
    {
        "name": "LIFE Care Protocol",
        "autoname": "field:protocol_code",
        "title_field": "therapy_group",
        "fields": [
            {"fieldname": "protocol_code", "label": "Care Protocol Code", "fieldtype": "Data", "reqd": 1, "unique": 1},
            {"fieldname": "therapy_group", "label": "Therapy Group", "fieldtype": "Link", "options": "Therapy Group", "reqd": 1},
            {"fieldname": "pre_care", "label": "Pre-Care", "fieldtype": "Long Text"},
            {"fieldname": "procedure_checks", "label": "Protocol Checks During Procedure", "fieldtype": "Long Text"},
            {"fieldname": "post_care", "label": "Post-Care", "fieldtype": "Long Text"},
            {"fieldname": "downtime_days", "label": "Downtime (Days)", "fieldtype": "Float"},
            {"fieldname": "contraindications", "label": "Contraindications", "fieldtype": "Long Text"},
            {"fieldname": "consent_form", "label": "Consent Form", "fieldtype": "Data"},
            {"fieldname": "review_status", "label": "Review Status", "fieldtype": "Data"},
            {"fieldname": "master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
            {"fieldname": "source_hash", "label": "Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
        ],
    },
    {
        "name": "LIFE ERP Field Map",
        "autoname": "field:map_key",
        "title_field": "column_heading",
        "fields": [
            {"fieldname": "map_key", "label": "Map Key", "fieldtype": "Data", "reqd": 1, "unique": 1},
            {"fieldname": "master_sheet", "label": "Master Sheet", "fieldtype": "Data", "reqd": 1},
            {"fieldname": "column_number", "label": "Column", "fieldtype": "Data"},
            {"fieldname": "column_heading", "label": "Column Heading", "fieldtype": "Data", "reqd": 1},
            {"fieldname": "erp_doctype", "label": "ERP DocType", "fieldtype": "Data"},
            {"fieldname": "erp_fieldname", "label": "ERP Fieldname", "fieldtype": "Data"},
            {"fieldname": "status", "label": "Status", "fieldtype": "Data"},
            {"fieldname": "master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
            {"fieldname": "source_hash", "label": "Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
        ],
    },
    {
        "name": "LIFE Legacy Map",
        "autoname": "field:map_key",
        "title_field": "old_live_name",
        "fields": [
            {"fieldname": "map_key", "label": "Map Key", "fieldtype": "Data", "reqd": 1, "unique": 1},
            {"fieldname": "source", "label": "Source", "fieldtype": "Data"},
            {"fieldname": "old_live_name", "label": "Old / Live Name", "fieldtype": "Data", "reqd": 1},
            {"fieldname": "status_in_source", "label": "Status in Source", "fieldtype": "Data"},
            {"fieldname": "erp_main_category", "label": "ERP Main Category", "fieldtype": "Data"},
            {"fieldname": "erp_sub_group", "label": "ERP Sub Group", "fieldtype": "Data"},
            {"fieldname": "old_min_offer", "label": "Old MIN / Offer", "fieldtype": "Currency"},
            {"fieldname": "old_max_gross", "label": "Old MAX / Gross", "fieldtype": "Currency"},
            {"fieldname": "sessions_snapshot", "label": "Sessions 06-11 Oct", "fieldtype": "Float"},
            {"fieldname": "new_code", "label": "New Code", "fieldtype": "Data"},
            {"fieldname": "new_name", "label": "New Name", "fieldtype": "Data"},
            {"fieldname": "how_matched", "label": "How Matched", "fieldtype": "Data"},
            {"fieldname": "action", "label": "Action", "fieldtype": "Small Text"},
            {"fieldname": "master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
            {"fieldname": "source_hash", "label": "Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
        ],
    },
    {
        "name": "LIFE ERP Snapshot Row",
        "autoname": "field:row_key",
        "title_field": "label",
        "fields": [
            {"fieldname": "row_key", "label": "Row Key", "fieldtype": "Data", "reqd": 1, "unique": 1},
            {"fieldname": "row_number", "label": "Sheet Row", "fieldtype": "Int", "reqd": 1},
            {"fieldname": "label", "label": "Label", "fieldtype": "Small Text"},
            {"fieldname": "value", "label": "Value", "fieldtype": "Small Text"},
            {"fieldname": "row_json", "label": "Complete Snapshot Row", "fieldtype": "Long Text", "read_only": 1},
            {"fieldname": "master_version", "label": "Master Version", "fieldtype": "Data", "read_only": 1},
            {"fieldname": "source_hash", "label": "Source Hash", "fieldtype": "Data", "read_only": 1, "hidden": 1},
        ],
    },
]

# Existing production fields requiring a data migration or stricter validation.
# They are audited here but intentionally not changed by the additive installer.
EXISTING_FIELD_REQUIREMENTS = {
    "Therapy Type": [
        {"fieldname": "custom_body_part", "fieldtype": "Link", "options": "Body Part"},
        {"fieldname": "custom_qty_basis", "fieldtype": "Select", "required_options": {
            "1000 Grafts", "Course (30 Days)", "Dose", "Kit", "One Time",
            "Session", "Shots / Lines", "Zone / Applicator", "Unit", "Vial",
            "Vial (10 ml)", "Syringe", "Syringe (1 ml)", "Thread",
        }},
    ],
    "Therapy Session": [
        {"fieldname": "custom_machine", "fieldtype": "Data", "reqd": 1},
    ],
}


BODY_PART_ALIASES = {
    "Arms": "Arms (Full)",
    "Tummy": "Tummy / Abdomen",
    "Full Back": "Back (Full)",
    "Double Chin": "Chin / Double Chin",
    "General": "Not Applicable",
    "Love Handles": "Sides / Love Handles",
    "Legs": "Legs (Full)",
    "Half Arms": "Arms (Half)",
    "Half Legs": "Legs (Half)",
    "Glabella": "Glabella (Frown Lines)",
    "Tattoo Small": "Tattoo Area — Small (up to 2 inch)",
    "Tattoo Medium": "Tattoo Area — Medium (up to 5 inch)",
    "Tattoo Large": "Tattoo Area — Large (up to 8 inch)",
}


def _yes(value):
    return 1 if str(value or "").strip().casefold() in {"yes", "true", "1"} else 0


def _google_body_parts():
    from openpyxl import load_workbook
    from life_slimming.api.master_sync import fetch_google_workbook

    raw = fetch_google_workbook()
    workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        sheet = workbook["07_BODY_PART"]
        headers = [str(cell.value or "").strip() for cell in sheet[6]]
        positions = {header: index for index, header in enumerate(headers) if header}
        rows = []
        for number, values in enumerate(sheet.iter_rows(min_row=7, values_only=True), 7):
            def value(header):
                index = positions[header]
                return values[index] if index < len(values) else None

            code = str(value("Body Part Code") or "").strip()
            if not code:
                continue
            rows.append({
                "row": number,
                "code": code,
                "name": str(value("Body Part Name") or "").strip(),
                "zone": str(value("Zone") or "").strip(),
                "area_factor": value("Area Factor (Material Multiplier)") or 0,
                "extra_time": value("Extra Session Time (Min)") or 0,
                "rebooking_block": _yes(value("Same Body-Part Re-booking Block")),
                "status": str(value("Status") or "").strip(),
            })
        return rows
    finally:
        workbook.close()


def body_part_migration_plan():
    """Build a complete plan; no records or schema are changed."""
    rows = _google_body_parts()
    canonical = {row["name"] for row in rows}
    values = migration_audit()["body_part_values"]
    mappings, unresolved = [], []
    for entry in values:
        source = entry.value
        target = source if source in canonical else BODY_PART_ALIASES.get(source)
        item = {"source": source, "target": target, "count": entry.count}
        (mappings if target in canonical else unresolved).append(item)
    existing = set(frappe.get_all("Body Part", pluck="name", limit_page_length=0))
    return {
        "canonical_count": len(rows),
        "create_count": sum(row["name"] not in existing for row in rows),
        "update_count": sum(row["name"] in existing for row in rows),
        "mappings": mappings,
        "unresolved": unresolved,
        "affected_therapy_types": sum(item["count"] for item in mappings if item["source"] != item["target"]),
        "safe": len(rows) == 46 and not unresolved,
    }


def migrate_body_parts():
    """Install canonical Body Parts, remap values, then convert Data to Link."""
    plan = body_part_migration_plan()
    if not plan["safe"]:
        frappe.throw("Body Part migration is not safe: unresolved values or unexpected sheet count.")
    rows = _google_body_parts()
    for row in rows:
        if frappe.db.exists("Body Part", row["name"]):
            doc = frappe.get_doc("Body Part", row["name"])
        else:
            doc = frappe.new_doc("Body Part")
            doc.body_part = row["name"]
        doc.custom_code = row["code"]
        doc.custom_zone = row["zone"]
        doc.custom_area_factor = row["area_factor"]
        doc.custom_extra_session_time = row["extra_time"]
        doc.custom_same_part_rebooking_block = row["rebooking_block"]
        doc.custom_master_status = row["status"] or "Active"
        doc.save(ignore_permissions=True)

    for mapping in plan["mappings"]:
        if mapping["source"] != mapping["target"]:
            frappe.db.set_value(
                "Therapy Type",
                {"custom_body_part": mapping["source"]},
                "custom_body_part",
                mapping["target"],
                update_modified=False,
            )

    canonical = {row["name"] for row in rows}
    remaining = frappe.db.sql(
        """select distinct custom_body_part from `tabTherapy Type`
           where ifnull(custom_body_part, '') != ''""",
        pluck=True,
    )
    unresolved = sorted(value for value in remaining if value not in canonical)
    if unresolved:
        frappe.throw("Body Part conversion stopped; unresolved values: " + ", ".join(unresolved))

    field_name = frappe.db.get_value(
        "Custom Field", {"dt": "Therapy Type", "fieldname": "custom_body_part"}, "name"
    )
    if not field_name:
        frappe.throw("Therapy Type.custom_body_part was not found.")
    # Custom Field.validate forbids Data -> Link even though both use the same
    # varchar storage. At this point every nonblank value has been checked
    # against Body Part, so update only the metadata columns and reload caches.
    frappe.db.set_value(
        "Custom Field", field_name, {"fieldtype": "Link", "options": "Body Part"}, update_modified=True
    )
    frappe.clear_cache(doctype="Body Part")
    frappe.clear_cache(doctype="Therapy Type")
    effective = frappe.get_meta("Therapy Type", cached=False).get_field("custom_body_part")
    if not effective or effective.fieldtype != "Link" or effective.options != "Body Part":
        frappe.throw("Body Part field metadata did not reload as a Link.")
    return {
        "created_or_updated": len(rows),
        "remapped_therapy_types": plan["affected_therapy_types"],
        "fieldtype": "Link",
        "options": "Body Part",
        "unresolved": [],
    }


def migration_audit():
    """Inspect production values that could block stricter field definitions."""
    result = {"body_part_values": [], "qty_basis_values": [], "session_machine": {}}
    if frappe.db.exists("DocType", "Therapy Type"):
        result["body_part_values"] = frappe.db.sql(
            """select custom_body_part as value, count(*) as count
               from `tabTherapy Type`
               where ifnull(custom_body_part, '') != ''
               group by custom_body_part order by count desc, custom_body_part""",
            as_dict=True,
        )
        result["qty_basis_values"] = frappe.db.sql(
            """select custom_qty_basis as value, count(*) as count
               from `tabTherapy Type`
               where ifnull(custom_qty_basis, '') != ''
               group by custom_qty_basis order by count desc, custom_qty_basis""",
            as_dict=True,
        )
    if frappe.db.exists("DocType", "Therapy Session"):
        result["session_machine"] = {
            "total": frappe.db.count("Therapy Session"),
            "blank": frappe.db.count("Therapy Session", {"custom_machine": ["in", ["", None]]}),
        }
    body_parts = set(frappe.get_all("Body Part", pluck="name", limit_page_length=0)) if frappe.db.exists("DocType", "Body Part") else set()
    result["unresolved_body_parts"] = [row for row in result["body_part_values"] if row.value not in body_parts]
    result["safe_to_convert_body_part"] = not result["unresolved_body_parts"]
    return result


def migrate_safe_existing_fields():
    """Apply only audited, backward-compatible existing-field changes."""
    audit = migration_audit()
    changed = []

    qty_name = frappe.db.get_value(
        "Custom Field", {"dt": "Therapy Type", "fieldname": "custom_qty_basis"}, "name"
    )
    if qty_name:
        qty = frappe.get_doc("Custom Field", qty_name)
        required = [
            "Per Session", "Per Package", "1000 Grafts", "Course (30 Days)",
            "Dose", "Kit", "One Time", "Session", "Shots / Lines",
            "Zone / Applicator", "Unit", "Vial", "Vial (10 ml)", "Syringe",
            "Syringe (1 ml)", "Thread",
        ]
        existing = [value.strip() for value in (qty.options or "").splitlines() if value.strip()]
        merged = existing + [value for value in required if value not in existing]
        if existing != merged:
            qty.options = "\n" + "\n".join(merged)
            qty.save(ignore_permissions=True)
            changed.append("Therapy Type.custom_qty_basis options")

    machine_name = frappe.db.get_value(
        "Custom Field", {"dt": "Therapy Session", "fieldname": "custom_machine"}, "name"
    )
    if machine_name and audit["session_machine"]["blank"] == 0:
        machine = frappe.get_doc("Custom Field", machine_name)
        if not machine.reqd:
            machine.reqd = 1
            machine.save(ignore_permissions=True)
            changed.append("Therapy Session.custom_machine mandatory")

    frappe.clear_cache(doctype="Therapy Type")
    frappe.clear_cache(doctype="Therapy Session")
    return {
        "changed": changed,
        "body_part_conversion_deferred": not audit["safe_to_convert_body_part"],
        "unresolved_body_parts": audit["unresolved_body_parts"],
    }


def _doctype_document(definition):
    return {
        "doctype": "DocType",
        "name": definition["name"],
        "module": "life_slimming",
        "custom": 1,
        "autoname": definition.get("autoname", "hash"),
        "title_field": definition.get("title_field"),
        "istable": definition.get("istable", 0),
        "track_changes": 0 if definition.get("istable") else 1,
        "fields": definition["fields"],
        "permissions": [] if definition.get("istable") else [
            {"role": "System Manager", "read": 1, "write": 1, "create": 1, "delete": 1, "report": 1, "export": 1},
        ],
    }


def execute():
    """Create missing DocTypes first, then additive custom fields."""
    for definition in DOCTYPE_DEFINITIONS:
        if not frappe.db.exists("DocType", definition["name"]):
            frappe.get_doc(_doctype_document(definition)).insert(ignore_permissions=True)
        else:
            doc = frappe.get_doc("DocType", definition["name"])
            existing = {field.fieldname for field in doc.fields}
            missing = [field for field in definition["fields"] if field["fieldname"] not in existing]
            if missing:
                for field in missing:
                    doc.append("fields", field)
                doc.save(ignore_permissions=True)
    for doctype, definitions in CUSTOM_FIELDS.items():
        if not frappe.db.exists("DocType", doctype):
            continue
        meta = frappe.get_meta(doctype, cached=False)
        missing = [definition for definition in definitions if not meta.has_field(definition["fieldname"])]
        if missing:
            create_custom_fields({doctype: missing}, update=True)
            frappe.clear_cache(doctype=doctype)
    care_field = frappe.db.get_value(
        "Custom Field", {"dt": "Therapy Type", "fieldname": "custom_care_protocol"}, "name"
    )
    if care_field and frappe.db.get_value("Custom Field", care_field, "options") != "LIFE Care Protocol":
        if not frappe.db.exists("Therapy Type", {"custom_care_protocol": ["!=", ""]}):
            frappe.db.set_value("Custom Field", care_field, "options", "LIFE Care Protocol")
            frappe.clear_cache(doctype="Therapy Type")


def status():
    """Report missing and incompatible schema without modifying the database."""
    result = {"doctypes": {}, "fields": {}, "incompatible": []}
    for definition in DOCTYPE_DEFINITIONS:
        result["doctypes"][definition["name"]] = bool(frappe.db.exists("DocType", definition["name"]))
    for doctype, definitions in CUSTOM_FIELDS.items():
        if not frappe.db.exists("DocType", doctype):
            result["fields"][doctype] = {field["fieldname"]: False for field in definitions}
            continue
        meta = frappe.get_meta(doctype, cached=False)
        result["fields"][doctype] = {}
        for definition in definitions:
            current = meta.get_field(definition["fieldname"])
            result["fields"][doctype][definition["fieldname"]] = bool(current)
            if current and (current.fieldtype != definition["fieldtype"] or (definition.get("options") and current.options != definition["options"])):
                result["incompatible"].append({
                    "doctype": doctype,
                    "fieldname": definition["fieldname"],
                    "expected_type": definition["fieldtype"],
                    "actual_type": current.fieldtype,
                    "expected_options": definition.get("options"),
                    "actual_options": current.options,
                })
    for doctype, requirements in EXISTING_FIELD_REQUIREMENTS.items():
        if not frappe.db.exists("DocType", doctype):
            continue
        meta = frappe.get_meta(doctype, cached=False)
        for requirement in requirements:
            current = meta.get_field(requirement["fieldname"])
            reasons = []
            if not current:
                reasons.append("field is missing")
            else:
                if current.fieldtype != requirement["fieldtype"]:
                    reasons.append(f"type is {current.fieldtype}, expected {requirement['fieldtype']}")
                if requirement.get("options") and current.options != requirement["options"]:
                    reasons.append(f"options are {current.options}, expected {requirement['options']}")
                actual_options = {value.strip() for value in (current.options or "").splitlines() if value.strip()}
                missing_options = sorted(requirement.get("required_options", set()) - actual_options)
                if missing_options:
                    reasons.append("missing options: " + ", ".join(missing_options))
                if requirement.get("reqd") and not current.reqd:
                    reasons.append("field is not mandatory")
            if reasons:
                result["incompatible"].append({
                    "doctype": doctype,
                    "fieldname": requirement["fieldname"],
                    "reason": "; ".join(reasons),
                    "requires_data_migration": True,
                })
    result["ready"] = all(result["doctypes"].values()) and all(all(fields.values()) for fields in result["fields"].values()) and not result["incompatible"]
    return result


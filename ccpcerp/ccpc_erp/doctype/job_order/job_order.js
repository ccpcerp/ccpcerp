// Copyright (c) 2026, CCPC and contributors
// For license information, please see license.txt

function set_job_order_priority_requirement(frm) {
	if (frm.is_new() || frm.doc.priority) frm.__priority_required = true;
	if (frm.__priority_required === undefined) frm.__priority_required = false;
	frm.set_df_property("priority", "reqd", frm.__priority_required ? 1 : 0);
}

frappe.ui.form.on("Job Order", {
	refresh(frm) {
		set_job_order_priority_requirement(frm);
		ccpcerp.equipment_department.initialize_row(frm, frm.doctype, frm.doc.name);
	},

	setup(frm) {
		frm.set_query("equipment", () => ({
			filters: { company: frm.doc.company, status: "Active" },
		}));
		frm.set_query("affected_component_assignment", () => ({
			filters: {
				equipment: frm.doc.equipment || "",
				company: frm.doc.company || "",
				operational_asset: ["is", "set"],
				removed_on: ["is", "not set"],
			},
		}));
		frm.set_query("department", () => ({
			filters: { company: frm.doc.company, disabled: 0, is_group: 0 },
		}));
	},

	work_request(frm) {
		if (!frm.is_new() || !frm.doc.work_request) return;
		frappe.db.get_value(
			"Work Request",
			frm.doc.work_request,
			[
				"company",
				"equipment",
				"equipment_asset_assignment",
				"asset",
				"affected_component_assignment",
				"operational_asset",
				"component_position",
				"equipment_description",
				"asset_location",
				"department",
				"problem_description",
				"priority",
				"maintenance_section",
				"requested_by",
			],
			(r) => r && frm.set_value(r)
		);
	},

	equipment(frm) {
		if (frm.doc.work_request) return;
		if (!frm.doc.equipment) {
			ccpcerp.equipment_department.default_from_equipment(frm, frm.doctype, frm.doc.name);
			frm.set_value("equipment_description", "");
			return;
		}
		return ccpcerp.equipment_department.default_from_equipment(
			frm,
			frm.doctype,
			frm.doc.name,
			{
				on_context: (context) =>
					frm.set_value({
						equipment_description: context.equipment_description,
						company: context.company,
					}),
			}
		);
	},
});

if (typeof module !== "undefined") {
	module.exports = { set_job_order_priority_requirement };
}

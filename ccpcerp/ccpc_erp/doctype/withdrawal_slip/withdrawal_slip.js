// Copyright (c) 2026, CCPC and contributors
// For license information, please see license.txt

const withdrawal_equipment_defaults_key = "__withdrawal_equipment_defaults";

const request_intent_fields = [
	"requestor",
	"required_by",
	"job_order",
	"company",
	"source_warehouse",
	"requesting_company",
	"equipment",
	"department",
	"section",
	"work_for_department",
	"work_for_section",
	"physical_location",
	"purpose",
	"ccpc_material_use",
];

function can_edit_request_intent(frm) {
	const state = frm.doc.status || "Draft";
	if (state === "Draft") return true;
	if (state !== "Returned for Correction") return false;

	return (
		frappe.session.user === frm.doc.approving_supervisor ||
		frappe.session.user === "Administrator" ||
		frappe.user_roles.includes("System Manager")
	);
}

function can_edit_stockroom(frm) {
	if ((frm.doc.status || "Draft") !== "Stockroom Review") return false;
	return (
		frappe.session.user === "Administrator" ||
		frappe.user_roles.includes("System Manager") ||
		frappe.user_roles.includes("Stockroom Personnel")
	);
}

function apply_form_permissions(frm) {
	const request_editable = can_edit_request_intent(frm);
	const stockroom_editable = can_edit_stockroom(frm);

	for (const fieldname of request_intent_fields) {
		frm.set_df_property(fieldname, "read_only", request_editable ? 0 : 1);
	}

	frm.set_df_property("source_warehouse", "read_only", request_editable || stockroom_editable ? 0 : 1);
	frm.set_df_property("received_by", "read_only", stockroom_editable ? 0 : 1);
	for (const fieldname of ["issued_by_name", "issued_by", "issued_on"]) {
		frm.set_df_property(fieldname, "read_only", 1);
	}

	const grid = frm.fields_dict.items && frm.fields_dict.items.grid;
	if (!grid) return;

	frm.set_df_property("items", "read_only", request_editable || stockroom_editable ? 0 : 1);
	grid.cannot_add_rows = !request_editable;
	grid.cannot_delete_rows = !request_editable;

	for (const fieldname of ["item_code", "requested_qty", "remarks"]) {
		grid.update_docfield_property(fieldname, "read_only", request_editable ? 0 : 1);
	}
	for (const fieldname of [
		"item_name",
		"uom",
		"available_qty",
		"issued_qty",
		"shortage_qty",
		"returned_qty",
		"net_used_qty",
	]) {
		grid.update_docfield_property(fieldname, "read_only", 1);
	}
	for (const fieldname of [
		"issue_qty",
		"physical_discrepancy",
		"discrepancy_remarks",
		"stockroom_remarks",
	]) {
		grid.update_docfield_property(fieldname, "read_only", stockroom_editable ? 0 : 1);
	}

	grid.refresh();
}

function response_message(response) {
	return response && response.message ? response.message : response;
}

function can_create_material_issue(frm) {
	if (frm.is_new()) return false;
	if (frm.doc.status !== "Stockroom Review") return false;
	return (
		frappe.session.user === "Administrator" ||
		frappe.user_roles.includes("System Manager") ||
		frappe.user_roles.includes("Stockroom Personnel")
	);
}

async function issue_withdrawal_slip(frm) {
	if (!frm.doc.received_by) {
		frappe.msgprint(__("Enter Received By before issuing materials."));
		return;
	}
	if (frm.is_dirty()) {
		await frm.save();
	}

	frappe.confirm(
		__("Submit a Material Issue now? This will reduce stock and create accounting entries."),
		async () => {
			const response = await frappe.call({
				method: "ccpcerp.ccpc_erp.withdrawal_slip_stock.issue_withdrawal_slip",
				args: { withdrawal_slip: frm.doc.name },
				freeze: true,
				freeze_message: __("Posting Material Issue..."),
			});
			const result = response_message(response) || {};
			if (!result.submitted || !result.name) return;
			await frm.reload_doc();
			frappe.show_alert({
				message: __("Material Issue {0} was submitted.", [result.name]),
				indicator: "green",
			});
		}
	);
}

async function initialize_form_defaults(frm) {
	if (!frm.is_new()) return;
	const response = await frappe.call({
		method: "ccpcerp.ccpc_erp.doctype.withdrawal_slip.withdrawal_slip.get_form_defaults",
	});
	const defaults = response_message(response);
	const values = {};
	if (!frm.doc.company && defaults.company) values.company = defaults.company;
	if (!frm.doc.prepared_by_name && defaults.prepared_by_name) {
		values.prepared_by_name = defaults.prepared_by_name;
	}
	if (defaults.requesting_company && frm.doc.requesting_company !== defaults.requesting_company) {
		values.requesting_company = defaults.requesting_company;
	}
	if (defaults.department && frm.doc.department !== defaults.department) {
		values.department = defaults.department;
	}
	if (defaults.section && frm.doc.section !== defaults.section) {
		values.section = defaults.section;
	}
	if (!frm.doc.source_warehouse && defaults.source_warehouse) {
		values.source_warehouse = defaults.source_warehouse;
	}
	if (!frm.doc.required_by) values.required_by = frappe.datetime.get_today();
	if (Object.keys(values).length) await frm.set_value(values);
}

async function load_requestor_suggestions(frm) {
	const response = await frappe.call({
		method:
			"ccpcerp.ccpc_erp.doctype.withdrawal_slip.withdrawal_slip.get_requestor_suggestions",
	});
	const names = response_message(response) || [];
	const field = frm.fields_dict.requestor;
	if (field && field.set_data) {
		field.df.ignore_validation = 1;
		field.set_data(names);
	}
}

async function load_location_suggestions(frm) {
	const response = await frappe.call({
		method:
			"ccpcerp.ccpc_erp.doctype.withdrawal_slip.withdrawal_slip.get_physical_location_suggestions",
		args: { company: frm.doc.company || null },
	});
	const locations = response_message(response) || [];
	const field = frm.fields_dict.physical_location;
	if (field && field.set_data) {
		field.df.ignore_validation = 1;
		field.set_data(locations);
	}
}

async function get_equipment_context(equipment) {
	if (!equipment) return null;
	return response_message(
		await frappe.db.get_value("Equipment Registry", equipment, [
			"company",
			"department",
			"section",
			"equipment_description",
			"physical_location",
			"status",
		])
	);
}

async function initialize_equipment_defaults(frm) {
	if (!frm.doc.equipment) {
		delete frm[withdrawal_equipment_defaults_key];
		return;
	}
	const context = await get_equipment_context(frm.doc.equipment);
	if (!context) return;
	frm[withdrawal_equipment_defaults_key] = {
		equipment: frm.doc.equipment,
		department: context.department,
		section: context.section,
		physical_location: context.physical_location,
	};
}

async function default_from_equipment(frm) {
	const equipment = frm.doc.equipment;
	if (!equipment) {
		delete frm[withdrawal_equipment_defaults_key];
		await frm.set_value("equipment_description", "");
		return;
	}

	const previous = frm[withdrawal_equipment_defaults_key];
	const context = await get_equipment_context(equipment);
	if (!context || frm.doc.equipment !== equipment) return;
	if (context.status !== "Active") {
		frappe.msgprint(__("Equipment must be Active for a new Withdrawal Slip."));
		return;
	}
	if (frm.doc.requesting_company && context.company !== frm.doc.requesting_company) {
		frappe.msgprint(__("Equipment must belong to the Requesting Company."));
		return;
	}

	const values = {
		equipment_description: context.equipment_description || "",
	};
		if (!frm.doc.work_for_department && context.department) {
		values.work_for_department = context.department;
	}
	if (!frm.doc.work_for_section && context.section) {
		values.work_for_section = context.section;
	}
	if (
		context.physical_location &&
		(!frm.doc.physical_location ||
			(previous && frm.doc.physical_location === previous.physical_location))
	) {
		values.physical_location = context.physical_location;
	}
	await frm.set_value(values);
	frm[withdrawal_equipment_defaults_key] = {
		equipment,
		department: context.department,
		section: context.section,
		physical_location: context.physical_location,
	};
}

async function refresh_item_row(frm, cdt, cdn) {
	const row = frappe.get_doc(cdt, cdn);
	if (!row.item_code || !frm.doc.source_warehouse) return;
	const response = await frappe.call({
		method:
			"ccpcerp.ccpc_erp.doctype.withdrawal_slip.withdrawal_slip.get_item_availability",
		args: {
			item_code: row.item_code,
			warehouse: frm.doc.source_warehouse,
		},
	});
	const values = response_message(response) || {};
	await frappe.model.set_value(cdt, cdn, {
		item_name: values.item_name || "",
		uom: values.uom || "",
		available_qty: values.available_qty || 0,
	});
}

function validate_requested_qty(frm, cdt, cdn) {
	const row = frappe.get_doc(cdt, cdn);
	const requested = flt(row.requested_qty);
	if (!requested || !row.item_code) return;

	const total = (frm.doc.items || [])
		.filter((item) => item.item_code === row.item_code)
		.reduce((sum, item) => sum + flt(item.requested_qty), 0);
	if (total <= flt(row.available_qty)) return;

	frappe.msgprint(
		__(
			"Total requested quantity for {0} cannot exceed available stock ({1}) in {2}.",
			[row.item_code, row.available_qty, frm.doc.source_warehouse]
		)
	);
	frappe.model.set_value(cdt, cdn, "requested_qty", 0);
}

function validate_issue_qty(frm, cdt, cdn) {
	const row = frappe.get_doc(cdt, cdn);
	const requested = flt(row.requested_qty);
	const issue = flt(row.issue_qty);

	if (issue > 0 && issue <= requested) return;

	if (issue > requested) {
		frappe.msgprint(
			__("Issue Qty cannot exceed Requested Qty ({0}).", [requested])
		);
	} else {
		frappe.msgprint(__("Issue Qty must be greater than zero."));
	}
	frappe.model.set_value(cdt, cdn, "issue_qty", requested);
}

const return_api = "ccpcerp.ccpc_erp.linked_return_api.";

function can_open_material_returns(frm) {
	return !frm.is_new() && ["Fully Issued", "Issued with Shortage"].includes(frm.doc.status)
		&& frm.doc.company && frm.doc.company === frm.doc.requesting_company
		&& (frm.doc.items || []).length === 1
		&& !["Guest", "Administrator", frm.doc.owner].includes(frappe.session.user)
		&& frappe.user_roles.includes("Stockroom Personnel");
}

function return_request_id() {
	// getRandomValues works on ordinary LAN HTTP too. Never fall back to Math.random.
	const bytes = new Uint8Array(16);
	globalThis.crypto.getRandomValues(bytes);
	return "return-" + Array.from(bytes, b => b.toString(16).padStart(2, "0")).join("");
}

function return_money(cents) {
	return "PHP " + (Number(cents) / 100).toFixed(2);
}

async function open_material_returns(frm, action) {
	if (!can_open_material_returns(frm) || frm.__ccpc_return_busy) return;
	if (frm.is_dirty()) {
		frappe.msgprint(__("Reload or save the Withdrawal Slip before opening material returns."));
		return;
	}
	const slip = frm.doc.name;
	frm.__ccpc_return_busy = true;
	try {
		const response = await frappe.call({
			method: return_api + "get_return_context", type: "POST",
			args: { withdrawal_slip: slip }, freeze: true,
			freeze_message: __("Checking material return history...")
		});
		if (frm.doc.name !== slip || frm.is_dirty() || !can_open_material_returns(frm)) return;
		const context = response_message(response);
		if (!context || !Array.isArray(context.records) || !Number.isSafeInteger(context.remaining_qty)
			|| !Number.isSafeInteger(context.unit_cost_cents)) throw new Error("Invalid return context");
		if (action === "history") {
			show_material_return_history(context);
			return;
		}
		show_material_return_dialog(frm, slip, context, action);
	} finally {
		frm.__ccpc_return_busy = false;
	}
}

function return_context_fields(context) {
	return [
		{fieldname: "item", label: __("Item"), fieldtype: "Data", read_only: 1, default: context.item_code},
		{fieldname: "issued", label: __("Issued quantity"), fieldtype: "Int", read_only: 1, default: context.issued_qty},
		{fieldname: "returned", label: __("Returned quantity (net)"), fieldtype: "Int", read_only: 1, default: context.returned_qty},
		{fieldname: "remaining", label: __("Remaining return allowance"), fieldtype: "Int", read_only: 1, default: context.remaining_qty},
		{fieldname: "cost", label: __("Original cost per unit"), fieldtype: "Data", read_only: 1, default: return_money(context.unit_cost_cents)}
	];
}

function show_material_return_history(context) {
	const dialog = new frappe.ui.Dialog({
		title: __("Material Return History"),
		fields: [...return_context_fields(context), {fieldname: "history", fieldtype: "HTML"}]
	});
	const wrapper = dialog.fields_dict.history.$wrapper.empty();
	for (const record of context.records) {
		// Text only: audit identifiers and document names are never interpolated as HTML.
		$("<div>").addClass("mb-2").text([
			record.name, record.receipt, __("Quantity: {0}", [record.quantity]),
			return_money(record.cost_cents), record.reversed ? __("Reversed") : __("Active")
		].join(" | ")).appendTo(wrapper);
	}
	if (!context.records.length) $("<div>").text(__("No material returns yet.")).appendTo(wrapper);
	dialog.show();
}

function show_material_return_dialog(frm, slip, context, action) {
	const reversing = action === "reverse";
	const eligible = context.records.filter(r => r.can_reverse && !r.reversed);
	if ((!reversing && context.remaining_qty <= 0) || (reversing && !eligible.length)) {
		frappe.msgprint(reversing ? __("No return is eligible for reversal by your account.") : __("No remaining material quantity can be returned."));
		return;
	}
	const fields = return_context_fields(context);
	if (reversing) {
		fields.push({fieldname: "material_return", label: __("Return to reverse"), fieldtype: "Select",
			options: eligible.map(r => r.name), reqd: 1});
		fields.push({fieldname: "reason", label: __("Reason for physical reversal"), fieldtype: "Small Text", reqd: 1});
	} else {
		fields.push({fieldname: "requested_qty", label: __("Quantity physically returned"), fieldtype: "Data", default: "1", reqd: 1});
	}
	const requestId = return_request_id();
	let pending = false;
	let attempted = false;
	const dialog = new frappe.ui.Dialog({
		title: reversing ? __("Reverse Material Return") : __("Return Materials"),
		fields,
		primary_action_label: reversing ? __("Confirm reversal") : __("Confirm return"),
		primary_action(values) {
			if (pending || attempted || frm.__ccpc_return_busy) return;
			if (frm.doc.name !== slip || frm.is_dirty() || !can_open_material_returns(frm)) {
				frappe.msgprint(__("Withdrawal Slip changed. Close this dialog and reload."));
				return;
			}
			const args = {withdrawal_slip: slip, request_id: requestId};
			let confirmation;
			if (reversing) {
				const record = eligible.find(r => r.name === values.material_return);
				const reason = String(values.reason || "").trim();
				if (!record || !reason || reason.length > 500) {
					frappe.msgprint(__("Select an eligible return and enter a reason of 1–500 characters."));
					return;
				}
				args.material_return = record.name;
				args.reason = reason;
				confirmation = __("Post a physical Material Issue of {0} unit(s) and restore {1} expense?", [record.quantity, return_money(record.cost_cents)]);
			} else {
				const raw = String(values.requested_qty || "").trim();
				const qty = Number(raw);
				if (!/^[1-9][0-9]*$/.test(raw) || !Number.isSafeInteger(qty) || qty > context.remaining_qty) {
					frappe.msgprint(__("Enter a positive whole quantity within the remaining allowance."));
					return;
				}
				args.requested_qty = qty;
				confirmation = __("Receive {0} unit(s) into stock and credit {1} expense?", [qty, return_money(qty * context.unit_cost_cents)]);
			}
			pending = true;
			frappe.confirm(confirmation, async () => {
				if (attempted || frm.__ccpc_return_busy || frm.doc.name !== slip || frm.is_dirty() || !can_open_material_returns(frm)) {
					pending = false;
					return;
				}
				attempted = true;
				frm.__ccpc_return_busy = true;
				dialog.get_primary_btn().prop("disabled", true);
				try {
					const result = response_message(await frappe.call({
						method: return_api + (reversing ? "submit_reversal" : "submit_return"), type: "POST", args,
						freeze: true, freeze_message: __("Posting material transaction...")
					}));
					if (!result || !result.submitted || result.name !== requestId) throw new Error("Unconfirmed material posting");
					dialog.hide();
					if (frm.doc.name === slip) await frm.reload_doc();
					frappe.show_alert({message: __("Material transaction {0} was submitted.", [result.name]), indicator: "green"});
				} catch (error) {
					// A lost response may follow a successful commit. Never generate a new
					// request from this dialog or automatically retry an uncertain write.
					dialog.hide();
					frappe.msgprint(__("Posting was not confirmed. Reload the Withdrawal Slip and check Return History before trying again. Request: {0}", [requestId]));
				} finally {
					frm.__ccpc_return_busy = false;
					pending = false;
				}
			}, () => { pending = false; });
		}
	});
	dialog.show();
}

function add_material_return_buttons(frm) {
	if (!can_open_material_returns(frm)) return;
	for (const [label, action] of [["Return Materials", "return"], ["View Return History", "history"], ["Reverse Material Return", "reverse"]]) {
		frm.add_custom_button(__(label), () => open_material_returns(frm, action), __("Stockroom"));
	}
}

frappe.ui.form.on("Withdrawal Slip", {
	refresh(frm) {
		apply_form_permissions(frm);
		add_material_return_buttons(frm);
		if (can_create_material_issue(frm)) {
			frm.add_custom_button(
				__("Issue Materials"),
				() => issue_withdrawal_slip(frm),
				__("Stockroom")
			);
		}
	},

	async onload(frm) {
		await initialize_form_defaults(frm);
		await initialize_equipment_defaults(frm);
		await load_requestor_suggestions(frm);
		await load_location_suggestions(frm);
	},

	setup(frm) {
		frm.set_query("equipment", () => ({
			filters: { company: frm.doc.requesting_company, status: "Active" },
		}));
		frm.set_query("department", () => ({
			filters: { company: frm.doc.requesting_company, disabled: 0, is_group: 0 },
		}));
		frm.set_query("section", () => ({
			filters: { department: frm.doc.department, disabled: 0 },
		}));
		frm.set_query("work_for_department", () => ({
			filters: { disabled: 0, is_group: 0 },
		}));
		frm.set_query("work_for_section", () => ({
			filters: { department: frm.doc.work_for_department, disabled: 0 },
		}));
		frm.set_query("job_order", () => ({
			filters: { company: frm.doc.company },
		}));
		frm.set_query("item_code", "items", () => ({
			filters: { disabled: 0, is_stock_item: 1 },
		}));
		frm.set_query("source_warehouse", () => ({
			filters: { company: frm.doc.company, disabled: 0, is_group: 0 },
		}));
	},

	async company(frm) {
		await frm.set_value("source_warehouse", "");
		await load_location_suggestions(frm);
	},

	async requesting_company(frm) {
		if (frm.doc.department) await frm.set_value("department", "");
		if (frm.doc.section) await frm.set_value("section", "");
	},

	async department(frm) {
		if (frm.doc.section) await frm.set_value("section", "");
	},

	async work_for_department(frm) {
		if (frm.doc.work_for_section) await frm.set_value("work_for_section", "");
	},

	async job_order(frm) {
		if (!frm.doc.job_order) return;
		const context = response_message(
			await frappe.db.get_value("Job Order", frm.doc.job_order, [
				"company",
				"equipment",
				"department",
				"asset_location",
			])
		);
		if (!context) return;

		const values = {};
		if (context.company) values.company = context.company;
		values.equipment = context.equipment || "";
		if (!frm.doc.work_for_department && context.department) {
			values.work_for_department = context.department;
		}
		if (!context.equipment && !frm.doc.physical_location && context.asset_location) {
			values.physical_location = context.asset_location;
		}
		await frm.set_value(values);
		if (context.equipment) await default_from_equipment(frm);
	},

	async equipment(frm) {
		await default_from_equipment(frm);
	},

	status(frm) {
		apply_form_permissions(frm);
	},
});

frappe.ui.form.on("Withdrawal Slip Item", {
	async item_code(frm, cdt, cdn) {
		await refresh_item_row(frm, cdt, cdn);
	},

	requested_qty: validate_requested_qty,
	issue_qty: validate_issue_qty,
});

import frappe
from frappe import _
from frappe.utils import get_datetime, now_datetime


from ccpcerp.ccpc_erp import operational_repair_snapshot as component


SNAPSHOT_FIELDS = ("equipment_asset_assignment", "asset") + component.FIELDS


def get_current_equipment_asset(equipment, at_time=None):
	"""Return only a legacy singleton Asset assignment.

	Operational components require a separately selected, immutable snapshot;
	never infer the affected component from installation order.
	"""
	if not equipment:
		return (None, None)

	at_time = get_datetime(at_time or now_datetime())
	assignments = frappe.get_all(
		"Equipment Asset Assignment",
		filters={"equipment": equipment, "installed_on": ["<=", at_time]},
		fields=["name", "asset", "removed_on", "operational_asset"],
		order_by="installed_on desc",
	)
	for assignment in assignments:
		if assignment.get("operational_asset"):
			continue
		if not assignment.removed_on or get_datetime(assignment.removed_on) > at_time:
			return (assignment.name, assignment.asset)
	return (None, None)


def set_new_equipment_snapshot(doc, equipment_context):
	"""Set an authoritative snapshot on a new Work Request or standalone Job Order."""
	if not doc.is_new():
		return
	if doc.get("affected_component_assignment"):
		if not equipment_context:
			frappe.throw(_("An affected component requires an Equipment context."))
		set_selected_component_snapshot(doc)
		# Legacy financial snapshots remain separate; do not turn an optional
		# operational-to-financial alias into a financial repair transaction.
		doc.equipment_asset_assignment = None
		doc.asset = None
		return
	for field in component.FIELDS:
		doc.set(field, None)
	assignment, asset = get_current_equipment_asset(doc.equipment) if equipment_context else (None, None)
	doc.equipment_asset_assignment = assignment
	doc.asset = asset


def set_selected_component_snapshot(doc):
	"""Admit explicit current component; never guess from newest assignment."""
	from ccpcerp.ccpc_erp import operational_assignment_service as service
	actor = service.authority(doc.company)
	eq = service.locked("Equipment Registry", doc.equipment)
	service.grant(actor, "Department", eq.department)
	dept = service.locked("Department", eq.department)
	service.require(dept.company == doc.company and not dept.disabled and not dept.is_group,
	                "Invalid component equipment department.")
	service.native_permission("Equipment Registry", eq.name, actor, "read")
	row = service.locked(service.ASSIGNMENT, doc.affected_component_assignment)
	service.native_permission(service.ASSIGNMENT, row.name, actor, "read")
	service.require(bool(row.operational_asset), "Select an operational component assignment.")
	unit = service.locked(service.UNIT, row.operational_asset)
	try:
		values = component.selected_snapshot(selection=doc.affected_component_assignment,
		    equipment=doc.equipment, company=doc.company, department=doc.department,
		    position=eq, assignment=row, unit=unit, as_of=now_datetime())
	except ValueError as exc:
		frappe.throw(str(exc), frappe.ValidationError)
	doc.update(values)


def validate_snapshot_immutable(doc):
	"""Prevent changes to snapshots after first save, including historical blanks."""
	if doc.is_new():
		return
	before = doc.get_doc_before_save()
	if not before:
		return
	try:
		component.assert_immutable(before, doc)
	except ValueError as exc:
		frappe.throw(str(exc), frappe.ValidationError)
	for fieldname in ("equipment_asset_assignment", "asset"):
		if doc.get(fieldname) != before.get(fieldname):
			frappe.throw(_("{0} cannot be changed after the document is saved.").format(
				frappe.bold(doc.meta.get_label(fieldname))
			))

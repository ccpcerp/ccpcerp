# Copyright (c) 2026, CCPC and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import get_datetime, now_datetime


INELIGIBLE_ASSET_STATUSES = frozenset({"Sold", "Scrapped", "Capitalized"})
IMMUTABLE_FIELDS = ("equipment", "asset", "company", "installed_on",
                    "operational_asset", "component_position", "component_position_key")
OPERATIONAL_TOKEN = object()
ER_CHECKREAD = 1020


def get_wrapped_database_errno(error):
	"""Return the errno from a database exception wrapped by Frappe."""
	original = error.__cause__
	if original is None and error.args and isinstance(error.args[0], BaseException):
		original = error.args[0]
	return original.args[0] if original and original.args else None


class EquipmentAssetAssignment(Document):
	def before_validate(self):
		if self.is_new() and self.equipment:
			self.company = frappe.db.get_value("Equipment Registry", self.equipment, "company")

	def validate(self):
		if self.get("operational_asset"):
			self.validate_operational_assignment()
			return
		if not self.asset or self.get("component_position") or self.get("component_position_key"):
			frappe.throw(_("A legacy assignment requires a financial Asset and no component position."))
		self.validate_dates()
		self.validate_immutability()
		if self.is_new():
			self.lock_assignment_resources()
			self.validate_equipment()
			self.validate_asset()
		self.validate_overlap(for_update=self.is_new())


	def validate_operational_assignment(self):
		"""Private service must admit and lock all affected resources first."""
		from ccpcerp.ccpc_erp.operational_assignment_state import component_key
		if self.flags.get("_ccpc_operational_assignment_token") is not OPERATIONAL_TOKEN:
			frappe.throw(_("Operational assignments require the authorized service."), frappe.PermissionError)
		self.validate_dates()
		if self.removed_on and get_datetime(self.removed_on) > now_datetime():
			frappe.throw(_("Removed On cannot be in the future for operational assignments."))
		try:
			if self.component_position_key != component_key(self.component_position):
				raise ValueError("Component position key mismatch")
		except ValueError as exc:
			frappe.throw(str(exc), frappe.ValidationError)
		self.validate_immutability()
		if not self.is_new():
			before = self.get_doc_before_save()
			if not before or before.removed_on or not self.removed_on:
				frappe.throw(_("Operational assignments may only be closed once."))
			if self.remarks != before.remarks:
				frappe.throw(_("Original operational assignment remarks are immutable."))


	def lock_assignment_resources(self):
		"""Serialize assignment creation for the referenced Equipment and Asset."""
		# Keep this order deterministic across transactions to reduce deadlock risk.
		frappe.db.get_value("Equipment Registry", self.equipment, "name", for_update=True)
		frappe.db.get_value("Asset", self.asset, "name", for_update=True)

	def validate_dates(self):
		installed_on = get_datetime(self.installed_on)
		if installed_on and installed_on > now_datetime():
			frappe.throw(_("Installed On cannot be in the future."))
		if self.removed_on:
			if get_datetime(self.removed_on) <= installed_on:
				frappe.throw(_("Removed On must be later than Installed On."))
			if not self.removal_reason:
				frappe.throw(_("Removal Reason is required when an assignment is closed."))

	def validate_equipment(self):
		equipment = frappe.db.get_value(
			"Equipment Registry", self.equipment, ["company", "status"], as_dict=True
		)
		if not equipment:
			frappe.throw(_("Equipment Registry {0} does not exist.").format(frappe.bold(self.equipment)))
		if equipment.status != "Active":
			frappe.throw(_("Equipment Registry must be Active for a new Asset assignment."))
		if self.company != equipment.company:
			frappe.throw(_("Company must be derived from the selected Equipment Registry."))

	def validate_asset(self):
		asset = frappe.db.get_value("Asset", self.asset, ["company", "docstatus", "status"], as_dict=True)
		if not asset:
			frappe.throw(_("Asset {0} does not exist.").format(frappe.bold(self.asset)))
		if asset.docstatus != 1:
			frappe.throw(_("Asset must be submitted for a new Equipment assignment."))
		if asset.company != self.company:
			frappe.throw(_("Asset and Equipment Registry must belong to the same Company."))
		if asset.status in INELIGIBLE_ASSET_STATUSES:
			frappe.throw(_("Asset status {0} is not eligible for assignment.").format(frappe.bold(asset.status)))

	def validate_immutability(self):
		if self.is_new():
			return
		before = self.get_doc_before_save()
		if not before:
			return
		for fieldname in IMMUTABLE_FIELDS:
			current_value = self.get(fieldname)
			previous_value = before.get(fieldname)
			if fieldname in ("operational_asset", "component_position", "component_position_key"):
				current_value = current_value or None
				previous_value = previous_value or None
			if fieldname == "installed_on":
				current_value = get_datetime(current_value)
				previous_value = get_datetime(previous_value)
			if current_value != previous_value:
				frappe.throw(_("{0} cannot be changed after the assignment is saved.").format(
					frappe.bold(self.meta.get_label(fieldname))
				))
		if before.removed_on and self.removed_on != before.removed_on:
			frappe.throw(_("A closed assignment cannot be changed or reopened."))

	def validate_overlap(self, *, for_update=False):
		for fieldname, label in (("equipment", _("Equipment")), ("asset", _("Asset"))):
			filters = {fieldname: self.get(fieldname), "name": ["!=", self.name or ""]}
			if self.removed_on:
				filters["installed_on"] = ["<", self.removed_on]
			try:
				assignments = frappe.db.get_values(
					"Equipment Asset Assignment",
					filters=filters,
					fieldname=["name", "installed_on", "removed_on"],
					as_dict=True,
					for_update=for_update,
				)
			except frappe.QueryDeadlockError as error:
				if for_update and get_wrapped_database_errno(error) == ER_CHECKREAD:
					frappe.throw(_(
						"Another Equipment Asset Assignment changed concurrently. "
						"Your assignment was not saved. Please retry."
					))
				raise
			for assignment in assignments:
				if not assignment.removed_on or get_datetime(assignment.removed_on) > get_datetime(self.installed_on):
					frappe.throw(_("{0} assignment overlaps with {1}.").format(
						label, frappe.bold(assignment.name)
					))

	def on_trash(self):
		if self.get("operational_asset"):
			frappe.throw(_("Operational assignment history cannot be deleted."), frappe.PermissionError)
		if self.removed_on:
			frappe.throw(_("A closed historical assignment cannot be deleted."))
		for doctype in ("Work Request", "Job Order"):
			if frappe.db.exists(doctype, {"equipment_asset_assignment": self.name}):
				frappe.throw(_("Assignment cannot be deleted because it is referenced by {0}.").format(doctype))

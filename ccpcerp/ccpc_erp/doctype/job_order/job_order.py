# Copyright (c) 2026, CCPC and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.model.document import Document

from ccpcerp.ccpc_erp import operational_repair_snapshot as component
from ccpcerp.ccpc_erp.equipment_asset import (
	set_new_equipment_snapshot,
	validate_snapshot_immutable,
)
from ccpcerp.ccpc_erp.equipment_costing import (
	set_department_from_equipment,
	validate_department_company,
	validate_equipment,
)
from ccpcerp.ccpc_erp.work_request_job_order import (
	clear_work_request,
	sync_work_request,
	validate_new_job_order_relationship,
)


class JobOrder(Document):
	def before_validate(self):
		self.copy_work_request_context()
		if (self.is_new() or self._equipment_changed()) and not self.work_request:
			set_department_from_equipment(self)
		if self.is_new() and not self.work_request:
			set_new_equipment_snapshot(self, bool(getattr(self, "equipment", None)))

	def validate(self):
		self.validate_priority()
		validate_snapshot_immutable(self)
		self.validate_work_request_immutable()
		self.validate_duplicate_work_request()
		self.validate_work_request_context()
		validate_equipment(self.equipment, self.company, require_active=self._requires_active_equipment())
		validate_department_company(
			self.department,
			self.company,
			_("Job Order"),
			require_eligible=self._requires_eligible_department(),
		)

	def validate_priority(self):
		if self.is_new():
			if not self.priority:
				frappe.throw(_("Priority is required for a new Job Order."))
			return
		before = self.get_doc_before_save()
		if before and before.priority and not self.priority:
			frappe.throw(_("Priority cannot be cleared after it has been saved on a Job Order."))

	def after_insert(self):
		sync_work_request(self)

	def on_update(self):
		sync_work_request(self)

	def on_trash(self):
		if self.status not in (None, "", "Open"):
			frappe.throw(_("Only a blank or Open Job Order may be deleted."))
		clear_work_request(self)

	def copy_work_request_context(self):
		if not self.is_new() or not self.work_request:
			return
		work_request = frappe.get_doc("Work Request", self.work_request)
		try:
			values = component.historical_snapshot(work_request)
			if values["affected_component_assignment"]:
				work_request.check_permission("read")
			for field, value in values.items():
				if self.get(field) and self.get(field) != value:
					raise ValueError("Job Order component snapshot must match Work Request exactly")
			self.update(values)
		except ValueError as exc:
			frappe.throw(str(exc), frappe.ValidationError)
		for fieldname in (
			"company",
			"equipment",
			"equipment_description",
			"asset_location",
			"department",
			"problem_description",
			"priority",
			"maintenance_section",
			"requested_by",
			"equipment_asset_assignment",
			"asset",
		):
			if not self.get(fieldname):
				self.set(fieldname, work_request.get(fieldname))

	def validate_work_request_immutable(self):
		if self.is_new():
			return
		before = self.get_doc_before_save()
		old_work_request = (
			before.work_request
			if before
			else frappe.db.get_value("Job Order", self.name, "work_request")
		)
		if old_work_request and self.work_request != old_work_request:
			frappe.throw(_("Work Request cannot be changed or unlinked after the Job Order is saved."))

	def validate_duplicate_work_request(self):
		if not self.work_request:
			return
		existing = frappe.db.exists(
			"Job Order",
			{"work_request": self.work_request, "name": ["!=", self.name]},
		)
		if existing:
			frappe.throw(
				_("A Job Order ({0}) already exists for Work Request {1}.").format(
					frappe.bold(existing), frappe.bold(self.work_request)
				)
			)

	def validate_work_request_context(self):
		if not self.work_request:
			return
		work_request = frappe.get_doc("Work Request", self.work_request)
		if self.is_new():
			validate_new_job_order_relationship(work_request, self.name)
			if self.priority != work_request.priority:
				frappe.throw(_("Job Order Priority must match Work Request Priority when the relationship is created."))
		if self.company != work_request.company:
			frappe.throw(_("Job Order Company must match Work Request Company."))
		if self.equipment != work_request.equipment:
			frappe.throw(_("Job Order Equipment must match Work Request Equipment."))
		if self.is_new() and any(
			getattr(self, fieldname, None) != work_request.get(fieldname)
			for fieldname in ("equipment_asset_assignment", "asset")
		):
			frappe.throw(_("Job Order Asset snapshot must match Work Request exactly."))
		if self.is_new():
			try:
				if (component.historical_snapshot(self) != component.historical_snapshot(work_request)
						or (self.get("affected_component_assignment") and self.department != work_request.department)):
					raise ValueError("Job Order component snapshot must match Work Request exactly")
			except ValueError as exc:
				frappe.throw(str(exc), frappe.ValidationError)

	def _requires_active_equipment(self):
		if not self.equipment:
			return False
		if self.is_new():
			return True
		return self._equipment_changed()

	def _equipment_changed(self):
		before = self.get_doc_before_save()
		return not before or before.equipment != self.equipment

	def _requires_eligible_department(self):
		if self.is_new():
			return True
		before = self.get_doc_before_save()
		if not before or before.company != self.company or before.department != self.department:
			return True
		protected_statuses = {"Assigned", "In Progress", "Completed", "Closed", "Cancelled"}
		return self.status in protected_statuses and before.status != self.status

app_name = "ccpcerp"
app_title = "CCPC ERP"
app_publisher = "CCPC"
app_description = "CCPC Maintenance Management System"
app_email = "gani@ccpc.local"
app_license = "mit"

fixtures = [
	{
		"doctype": "Custom Field",
		"filters": [
			[
				"name",
				"in",
				[
					"Material Request-equipment",
					"Material Request-department",
					"Material Request-work_request",
					"Material Request-mrs",
					"Request for Quotation-mrs",
					"Supplier Quotation-mrs",
					"Purchase Order-mrs",
					"Purchase Order-ccpc_approval_status",
					"Purchase Receipt-mrs",
				],
			]
		],
	}
]

doctype_js = {
	"Purchase Order": "public/js/purchase_order_required_by.js",
	"Work Request": "public/js/equipment_costing.js",
	"Job Order": "public/js/equipment_costing.js",
	"Material Request": "public/js/equipment_costing.js",
	"Stock Entry": "public/js/equipment_costing.js",
	"Purchase Invoice": "public/js/equipment_costing.js",
	"Journal Entry": "public/js/equipment_costing.js",
	"Purchase Receipt": "public/js/equipment_costing.js",
}

doc_events = {
	"Department": {
		"validate": "ccpcerp.ccpc_erp.doctype.ccpc_personnel.ccpc_personnel.validate_department_manager_company",
	},
	"User": {
		"before_save": "ccpcerp.setup.ensure_operational_requestor_roles_on_user",
	},
	"Material Request": {
		"before_validate": [
			"ccpcerp.ccpc_erp.equipment_costing.preserve_material_request_work_request",
			"ccpcerp.ccpc_erp.equipment_costing.set_equipment_defaults",
		],
		"validate": "ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
		"before_submit": "ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
		"on_update": "ccpcerp.ccpc_erp.mrs_procurement.sync_material_request_status",
		"on_submit": "ccpcerp.ccpc_erp.mrs_procurement.sync_material_request_status",
		"on_cancel": "ccpcerp.ccpc_erp.mrs_procurement.sync_material_request_status",
	},
	"Request for Quotation": {
		"before_validate": "ccpcerp.ccpc_erp.mrs_procurement.set_request_for_quotation_mrs",
		"on_update": "ccpcerp.ccpc_erp.mrs_procurement.sync_request_for_quotation_status",
		"on_submit": "ccpcerp.ccpc_erp.mrs_procurement.sync_request_for_quotation_status",
		"on_cancel": "ccpcerp.ccpc_erp.mrs_procurement.sync_request_for_quotation_status",
		"after_delete": "ccpcerp.ccpc_erp.mrs_procurement.sync_request_for_quotation_status",
	},
	"Supplier Quotation": {
		"before_validate": "ccpcerp.ccpc_erp.mrs_procurement.set_supplier_quotation_mrs",
		"on_update": "ccpcerp.ccpc_erp.mrs_procurement.sync_supplier_quotation_status",
		"on_submit": "ccpcerp.ccpc_erp.mrs_procurement.sync_supplier_quotation_status",
		"on_cancel": "ccpcerp.ccpc_erp.mrs_procurement.sync_supplier_quotation_status",
		"after_delete": "ccpcerp.ccpc_erp.mrs_procurement.sync_supplier_quotation_status",
	},
	"Purchase Order": {
		"before_validate": [
			"ccpcerp.ccpc_erp.mrs_procurement.set_purchase_order_mrs",
			"ccpcerp.ccpc_erp.mrs_procurement.validate_purchase_order_source",
		],
		"on_update": "ccpcerp.ccpc_erp.mrs_procurement.sync_purchase_order_status",
		"on_submit": "ccpcerp.ccpc_erp.mrs_procurement.sync_purchase_order_status",
		"on_cancel": "ccpcerp.ccpc_erp.mrs_procurement.sync_purchase_order_status",
		"after_delete": "ccpcerp.ccpc_erp.mrs_procurement.sync_purchase_order_status",
	},
	"Stock Entry": {
		"before_validate": "ccpcerp.ccpc_erp.equipment_costing.set_equipment_defaults",
		"validate": [
			"ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
			"ccpcerp.ccpc_erp.withdrawal_slip_stock.validate_withdrawal_slip_stock_entry",
		],
		"before_submit": [
			"ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
			"ccpcerp.ccpc_erp.withdrawal_slip_stock.validate_withdrawal_slip_stock_entry",
		],
		"before_update_after_submit": [
			"ccpcerp.ccpc_erp.linked_return_posting.protect_return_voucher",
			"ccpcerp.ccpc_erp.withdrawal_slip_stock.validate_submitted_issue_equipment_snapshot",
		],
		"before_cancel": "ccpcerp.ccpc_erp.linked_return_posting.protect_return_voucher",
		"on_submit": "ccpcerp.ccpc_erp.withdrawal_slip_stock.sync_withdrawal_slip_issue_status",
		"on_cancel": [
			"ccpcerp.ccpc_erp.withdrawal_slip_stock.sync_withdrawal_slip_issue_status",
			"ccpcerp.ccpc_erp.moving_average_cancel_bin.reconcile_latest_issue_bin",
		],
	},
	"Sales Invoice": {
		"before_validate": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"before_submit": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"before_cancel": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"before_update_after_submit": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"on_trash": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"before_rename": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"before_discard": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
	},
	"Purchase Invoice": {
		"before_validate": [
			"ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
			"ccpcerp.ccpc_erp.equipment_costing.set_equipment_defaults",
		],
		"validate": "ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
		"before_submit": [
			"ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
			"ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
		],
		"before_cancel": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"before_update_after_submit": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"on_trash": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"before_rename": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
		"before_discard": "ccpcerp.ccpc_erp.intercompany_invoice_drafts.protect_review_invoice",
	},
	"Payment Entry": {
		"before_validate": "ccpcerp.ccpc_erp.intercompany_payment_guard.lock_review_payment_allocations",
		"before_submit": "ccpcerp.ccpc_erp.intercompany_payment_guard.lock_review_payment_allocations",
		"before_update_after_submit": "ccpcerp.ccpc_erp.intercompany_payment_guard.protect_submitted_allocations",
	},
	"Repost Payment Ledger": {
		"validate": "ccpcerp.ccpc_erp.intercompany_repost_guard.protect_payment_ledger_repost",
		"before_submit": "ccpcerp.ccpc_erp.intercompany_repost_guard.protect_payment_ledger_repost",
	},
	"Unreconcile Payment": {
		"before_submit": "ccpcerp.ccpc_erp.intercompany_payment_guard.protect_unreconciliation",
	},
	"Journal Entry": {
		"before_update_after_submit": "ccpcerp.ccpc_erp.intercompany_payment_guard.protect_submitted_allocations",
		"before_validate": [
			"ccpcerp.ccpc_erp.intercompany_payment_guard.lock_review_journal_allocations",
			"ccpcerp.ccpc_erp.equipment_costing.set_equipment_defaults",
		],
		"validate": "ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
		"before_submit": [
			"ccpcerp.ccpc_erp.intercompany_payment_guard.lock_review_journal_allocations",
			"ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
		],
	},
	"Purchase Receipt": {
		"before_validate": [
			"ccpcerp.ccpc_erp.equipment_costing.set_equipment_defaults",
			"ccpcerp.ccpc_erp.mrs_procurement.set_purchase_receipt_mrs",
		],
		"validate": "ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
		"before_submit": "ccpcerp.ccpc_erp.equipment_costing.validate_equipment_costing",
		"on_update": "ccpcerp.ccpc_erp.mrs_procurement.sync_purchase_receipt_status",
		"on_submit": [
			"ccpcerp.ccpc_erp.mrs_procurement.sync_purchase_receipt_status",
			"ccpcerp.ccpc_erp.mrs_procurement.notify_mrs_requestor_of_receipt",
		],
		"on_cancel": "ccpcerp.ccpc_erp.mrs_procurement.sync_purchase_receipt_status",
		"after_delete": "ccpcerp.ccpc_erp.mrs_procurement.sync_purchase_receipt_status",
	},
}

# Apps
# ------------------

# required_apps = []

# Each item in the list will be shown as an app in the apps page
# add_to_apps_screen = [
# 	{
# 		"name": "ccpcerp",
# 		"logo": "/assets/ccpcerp/logo.png",
# 		"title": "CCPC ERP",
# 		"route": "/ccpcerp",
# 		"has_permission": "ccpcerp.api.permission.has_app_permission"
# 	}
# ]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/ccpcerp/css/ccpcerp.css"
app_include_js = "/assets/ccpcerp/js/workspace_approval_shortcuts.js"

# include js, css files in header of web template
# web_include_css = "/assets/ccpcerp/css/ccpcerp.css"
# web_include_js = "/assets/ccpcerp/js/ccpcerp.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "ccpcerp/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Svg Icons
# ------------------
# include app icons in desk
# app_include_icons = "ccpcerp/public/icons.svg"

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# automatically load and sync documents of this doctype from downstream apps
# importable_doctypes = [doctype_1]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "ccpcerp.utils.jinja_methods",
# 	"filters": "ccpcerp.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "ccpcerp.install.before_install"
# Protected Finance DocTypes receive a default System Manager DocPerm from
# Frappe v16 unless it is explicitly audited and removed after DocType sync.
# This hook performs NO user-role assignments or financial data writes.
after_install = "ccpcerp.ccpc_erp.finance_doctype_security.harden_finance_mapping_doctype_permissions"

# Roles are defined before Page JSON sync (and before app installation),
# but no named user, source DocPerm or Company permission is ever assigned.
before_install = [
	"ccpcerp.ccpc_erp.pm_roles.ensure_lubrication_role",
	"ccpcerp.ccpc_erp.aircon_roles.ensure_aircon_role",
	"ccpcerp.setup.ensure_ccpc_group_executive_reporting_role",
	"ccpcerp.setup.ensure_bc_finance_mapping_roles",
]
before_migrate = before_install.copy()
after_migrate = "ccpcerp.setup.after_migrate"
boot_session = "ccpcerp.ccpc_erp.desktop_visibility.filter_boot_desktop_icons"

# Uninstallation
# ------------

# before_uninstall = "ccpcerp.uninstall.before_uninstall"
# after_uninstall = "ccpcerp.uninstall.after_uninstall"

# Integration Setup
# ------------------
# To set up dependencies/integrations with other apps
# Name of the app being installed is passed as an argument

# before_app_install = "ccpcerp.utils.before_app_install"
# after_app_install = "ccpcerp.utils.after_app_install"

# Integration Cleanup
# -------------------
# To clean up dependencies/integrations with other apps
# Name of the app being uninstalled is passed as an argument

# before_app_uninstall = "ccpcerp.utils.before_app_uninstall"
# after_app_uninstall = "ccpcerp.utils.after_app_uninstall"

# Build
# ------------------
# To hook into the build process

# after_build = "ccpcerp.build.after_build"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "ccpcerp.notifications.get_notification_config"

# All nine Finance evidence/scope/revision DocTypes are internal only. Even
# before an install/migrate cleanup, regular list and document access is denied.
_finance_internal_doctypes = (
	"CCPC Expense Mapping Scope", "CCPC Expense Mapping Revision",
	"CCPC Center Mapping Scope", "CCPC Center Mapping Revision",
	"CCPC Accounting Mapping Decision", "CCPC Mapping Decision Use",
	"CCPC Mapping Rejection Event", "CCPC Mapping Retirement Request",
	"CCPC Mapping Retirement Event",
)

permission_query_conditions = {
	"MRS": "ccpcerp.ccpc_erp.mrs_permissions.get_mrs_permission_query_conditions",
	**{doctype: "ccpcerp.ccpc_erp.finance_doctype_security.deny_protected_finance_list_access"
	   for doctype in _finance_internal_doctypes},
}

has_permission = {
	"MRS": "ccpcerp.ccpc_erp.mrs_permissions.has_mrs_permission",
	**{doctype: "ccpcerp.ccpc_erp.finance_doctype_security.deny_protected_finance_document_access"
	   for doctype in _finance_internal_doctypes},
}


extend_doctype_class = {
	"Repost Accounting Ledger": "ccpcerp.ccpc_erp.intercompany_repost_guard.RepostAccountingLedgerMixin",
	"Purchase Order": "ccpcerp.ccpc_erp.purchase_order_required_by.PurchaseOrderRequiredByMixin",
	"Transaction Deletion Record": (
		"ccpcerp.ccpc_erp.transaction_deletion_protection."
		"TransactionDeletionProtectionMixin"
	),
}

company_data_to_be_ignored = ["Intercompany Material Billing Batch"]

# Permissions
# -----------
# Permissions evaluated in scripted ways

# permission_query_conditions = {
# 	"Event": "frappe.desk.doctype.event.event.get_permission_query_conditions",
# }
#
# has_permission = {
# 	"Event": "frappe.desk.doctype.event.event.has_permission",
# }

# Document Events
# ---------------
# Hook on document methods and events

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"ccpcerp.tasks.all"
# 	],
# 	"daily": [
# 		"ccpcerp.tasks.daily"
# 	],
# 	"hourly": [
# 		"ccpcerp.tasks.hourly"
# 	],
# 	"weekly": [
# 		"ccpcerp.tasks.weekly"
# 	],
# 	"monthly": [
# 		"ccpcerp.tasks.monthly"
# 	],
# }

# Testing
# -------

# before_tests = "ccpcerp.install.before_tests"

# Extend DocType Class
# ------------------------------
#
# Specify custom mixins to extend the standard doctype controller.
# extend_doctype_class = {
# 	"Task": "ccpcerp.custom.task.CustomTaskMixin"
# }

# Overriding Methods
# ------------------------------
#
# override_whitelisted_methods = {
# 	"frappe.desk.doctype.event.event.get_events": "ccpcerp.event.get_events"
# }
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "ccpcerp.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------
# before_request = ["ccpcerp.utils.before_request"]
# after_request = ["ccpcerp.utils.after_request"]

# Job Events
# ----------
before_job = ["ccpcerp.ccpc_erp.intercompany_repost_guard.protect_repost_background_job"]

override_whitelisted_methods = {
	"erpnext.accounts.doctype.repost_payment_ledger.repost_payment_ledger.start_payment_ledger_repost":
		"ccpcerp.ccpc_erp.intercompany_repost_guard.start_payment_ledger_repost",
}
# after_job = ["ccpcerp.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Authentication and authorization
# --------------------------------

# auth_hooks = [
# 	"ccpcerp.auth.validate"
# ]

# Automatically update python controller files with type annotations for this app.
# export_python_type_annotations = True

# default_log_clearing_doctypes = {
# 	"Logging DocType Name": 30  # days to retain logs
# }

# Translation
# ------------
# List of apps whose translatable strings should be excluded from this app's translations.
# ignore_translatable_strings_from = []

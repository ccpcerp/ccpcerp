"""Internal linked-return posting candidate. Not exposed to HTTP.

One ordinary PHP Moving Average issue row, one receipt per return.
The caller owns the transaction; any exception requires full rollback.
Receipt linkage is through immutable CCPC Material Return, not the issue-only
Stock Entry.withdrawal_slip field. Do not commit from this module.
"""
import re

import frappe
from frappe.utils import now_datetime

from ccpcerp.ccpc_erp.linked_return_policy import ReturnPolicyError, allocate_return
from ccpcerp.ccpc_erp.linked_return_prepare import prepare_return_source
from ccpcerp.ccpc_erp.linked_return_source import _integer
from ccpcerp.ccpc_erp.withdrawal_slip_stock import sync_withdrawal_slip_issue_status_for_name


def _require(condition, message):
    if not condition:
        raise ReturnPolicyError(message)


def _verify_receipt(receipt, source, allocation):
    receipt.reload()
    _require(receipt.docstatus == 1 and receipt.purpose == "Material Receipt"
             and receipt.company == source.company and not receipt.withdrawal_slip
             and receipt.department == source.department and len(receipt.items) == 1,
             "Return receipt header mismatch.")
    row = receipt.items[0]
    _require(row.item_code == source.item and row.t_warehouse == source.warehouse
             and not row.s_warehouse and _integer(row.transfer_qty) == allocation.quantity
             and row.expense_account == source.expense_account and row.cost_center == source.cost_center
             and row.department == source.department, "Return receipt detail mismatch.")
    sle = frappe.db.sql(
        "SELECT item_code,warehouse,company,actual_qty,stock_value_difference,voucher_detail_no "
        "FROM `tabStock Ledger Entry` WHERE voucher_type='Stock Entry' AND voucher_no=%s "
        "AND is_cancelled=0 FOR UPDATE", (receipt.name,), as_dict=True)
    _require(len(sle) == 1 and sle[0].voucher_detail_no == row.name and sle[0].item_code == source.item
             and sle[0].warehouse == source.warehouse and sle[0].company == source.company
             and _integer(sle[0].actual_qty) == allocation.quantity
             and _integer(sle[0].stock_value_difference,100) == allocation.value_cents,
             "Return Stock Ledger mismatch.")
    gl = frappe.db.sql(
        "SELECT account,company,department,cost_center,debit,credit FROM `tabGL Entry` "
        "WHERE voucher_type='Stock Entry' AND voucher_no=%s AND is_cancelled=0 FOR UPDATE",
        (receipt.name,), as_dict=True)
    _require(gl and all(g.company == source.company for g in gl)
             and sum(_integer(g.debit,100) for g in gl) == allocation.value_cents
             and sum(_integer(g.credit,100) for g in gl) == allocation.value_cents,
             "Return GL totals mismatch.")
    expense = [g for g in gl if g.account == source.expense_account]
    _require(expense and all(g.department == source.department and g.cost_center == source.cost_center for g in expense)
             and sum(_integer(g.credit,100)-_integer(g.debit,100) for g in expense) == allocation.value_cents,
             "Return Department expense reversal mismatch.")
    return row.name


def _read_return_history(source):
    """Called only while original slip and source rows are locked.

    Reconcile every immutable record against its actual submitted receipt and
    active ledgers. Reject missing, unrelated or inconsistent evidence.
    """
    records = frappe.db.sql(
        "SELECT * FROM `tabCCPC Material Return` WHERE original_issue=%s OR withdrawal_slip=%s "
        "ORDER BY name FOR UPDATE",(source.voucher,source.slip),as_dict=True)
    quantity = cost = 0
    seen = set()
    for record in records:
        expected = dict(withdrawal_slip=source.slip,original_issue=source.voucher,
            original_issue_row=source.row,company=source.company,item_code=source.item,
            warehouse=source.warehouse,department=source.department,expense_account=source.expense_account,
            cost_center=source.cost_center,equipment_at_issue=source.equipment,
            equipment_code_at_issue=source.equipment_code,item_group_at_issue=source.item_group,
            expense_revision=source.expense_revision,center_revision=source.center_revision)
        _require(all((record.get(k) or "") == (v or "") for k,v in expected.items()),
                 "Prior return source provenance mismatch.")
        _require(record.name==record.request_id and record.receipt and record.receipt not in seen,
                 "Prior return identity mismatch.")
        seen.add(record.receipt)
        prior_qty = _integer(record.returned_qty)
        prior_cost = _integer(record.returned_cost_cents)
        prior = allocate_return(issued_qty=source.quantity,issue_cost_cents=source.cost_cents,
            returned_qty=quantity,returned_cost_cents=cost,requested_qty=prior_qty)
        _require(prior.value_cents==prior_cost,"Prior return cost mismatch.")
        # Lock receipt and detail before checking the actual ledger evidence.
        headers = frappe.db.sql("SELECT name FROM `tabStock Entry` WHERE name=%s FOR UPDATE",
                                (record.receipt,),as_dict=True)
        details = frappe.db.sql("SELECT name FROM `tabStock Entry Detail` WHERE parent=%s "
                                "AND parenttype='Stock Entry' FOR UPDATE",(record.receipt,),as_dict=True)
        _require(len(headers)==1 and len(details)==1 and details[0].name==record.receipt_row,
                 "Prior return receipt identity mismatch.")
        receipt = frappe.get_doc("Stock Entry",record.receipt)
        _require(_verify_receipt(receipt,source,prior)==record.receipt_row,
                 "Prior return receipt row mismatch.")
        quantity = prior.cumulative_quantity
        cost = prior.cumulative_value_cents
    children = frappe.db.sql(
        "SELECT w.issued_qty,w.returned_qty,w.net_used_qty FROM `tabWithdrawal Slip Item` w "
        "JOIN `tabStock Entry Detail` d ON d.withdrawal_slip_item=w.name "
        "WHERE d.name=%s AND w.parent=%s FOR UPDATE",(source.row,source.slip),as_dict=True)
    _require(len(children)==1 and _integer(children[0].issued_qty)==source.quantity
             and _integer(children[0].returned_qty)==quantity
             and _integer(children[0].net_used_qty)==source.quantity-quantity,
             "Recorded return history does not match Withdrawal Slip tracking.")
    return quantity,cost


def post_return(slip_name, voucher, row_name, requested_qty, request_id):
    """Internal cumulative return candidate; caller owns full rollback."""
    return _post_return(slip_name,voucher,row_name,requested_qty,request_id,allow_history=True)


def post_first_return(slip_name, voucher, row_name, requested_qty, request_id):
    """Preserve the previously verified first-return restriction."""
    return _post_return(slip_name,voucher,row_name,requested_qty,request_id,allow_history=False)


def _post_return(slip_name, voucher, row_name, requested_qty, request_id, *, allow_history):
    """Internal review service; rejects repeats rather than replaying success."""
    _require(isinstance(request_id,str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{7,79}",request_id),
             "A canonical unique return request identifier is required.")
    source = prepare_return_source(slip_name,voucher,row_name,allow_history=allow_history)
    quantity,cost = _read_return_history(source)
    _require(allow_history or quantity==0,"Return already recorded.")
    allocation = allocate_return(issued_qty=source.quantity,issue_cost_cents=source.cost_cents,
        returned_qty=quantity,returned_cost_cents=cost,requested_qty=requested_qty)
    _require(allocation.value_cents <= 2147483647 and allocation.quantity <= 2147483647,
             "Return exceeds current audit field capacity.")
    existing = frappe.db.sql(
        "SELECT name FROM `tabCCPC Material Return` WHERE request_id=%s FOR UPDATE",
        (request_id,),as_dict=True)
    _require(not existing,"Return already recorded or request identifier already used.")
    receipt = frappe.get_doc(dict(doctype="Stock Entry",stock_entry_type="Material Receipt",
        purpose="Material Receipt",company=source.company,department=source.department,
        remarks="Controlled CCPC material return: "+request_id,
        items=[dict(item_code=source.item,t_warehouse=source.warehouse,qty=allocation.quantity,
            basic_rate=allocation.value_cents / allocation.quantity / 100,
            expense_account=source.expense_account,cost_center=source.cost_center,department=source.department)]))
    receipt.flags.ignore_permissions = True
    receipt.insert(ignore_permissions=True)
    receipt.submit()
    receipt_row = _verify_receipt(receipt,source,allocation)
    record = frappe.get_doc(dict(doctype="CCPC Material Return",request_id=request_id,
        withdrawal_slip=source.slip,original_issue=source.voucher,original_issue_row=source.row,
        receipt=receipt.name,receipt_row=receipt_row,company=source.company,item_code=source.item,
        warehouse=source.warehouse,department=source.department,expense_account=source.expense_account,
        cost_center=source.cost_center,equipment_at_issue=source.equipment or None,
        equipment_code_at_issue=source.equipment_code or None,item_group_at_issue=source.item_group,
        expense_revision=source.expense_revision,center_revision=source.center_revision,
        returned_qty=allocation.quantity,returned_cost_cents=allocation.value_cents,
        returned_by=frappe.session.user,returned_at=now_datetime()))
    previous = getattr(frappe.flags,"ccpc_return_record_writer",None)
    try:
        frappe.flags.ccpc_return_record_writer = record
        record.insert(ignore_permissions=True)
    finally:
        frappe.flags.ccpc_return_record_writer = previous
    child = frappe.db.get_value("Stock Entry Detail",source.row,"withdrawal_slip_item")
    frappe.db.set_value("Withdrawal Slip Item",child,"returned_qty",allocation.cumulative_quantity,update_modified=False)
    sync_withdrawal_slip_issue_status_for_name(source.slip)
    totals = frappe.db.get_value("Withdrawal Slip Item",child,["issued_qty","returned_qty","net_used_qty"],as_dict=True)
    _require(_integer(totals.issued_qty)==source.quantity and _integer(totals.returned_qty)==allocation.cumulative_quantity
             and _integer(totals.net_used_qty)==allocation.remaining_quantity,"Return tracking mismatch.")
    return record.name


def protect_return_voucher(doc, method=None):
    """No cancellation or submitted edits of either voucher with active return evidence."""
    if doc.purpose not in ("Material Issue","Material Receipt"):
        return
    if doc.purpose == "Material Issue":
        if not doc.get("withdrawal_slip"):
            return
        frappe.db.sql("SELECT name FROM `tabWithdrawal Slip` WHERE name=%s FOR UPDATE",(doc.withdrawal_slip,))
    records = frappe.db.sql(
        "SELECT name FROM `tabCCPC Material Return` WHERE original_issue=%s OR receipt=%s FOR UPDATE",
        (doc.name,doc.name),as_dict=True)
    if records:
        frappe.throw("Material return evidence exists; cancelling or editing this voucher is not supported.")

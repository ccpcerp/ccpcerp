"""POST-only authenticated material return interface.

The Frappe request transaction owns commit/rollback. Never swallow posting
failures or commit here. All authority and source evidence are rechecked by
the posting service; the preview is not an authorization token.
"""
import re

import frappe

from ccpcerp.ccpc_erp.linked_return_policy import ReturnPolicyError
from ccpcerp.ccpc_erp.linked_return_prepare import _require_named_actor, prepare_return_source
from ccpcerp.ccpc_erp.linked_return_posting import _read_return_history, post_return, reverse_return


def _source_names(withdrawal_slip):
    _require_named_actor()
    frappe.get_doc("Withdrawal Slip", withdrawal_slip).check_permission("read")
    slips=frappe.db.sql("SELECT name FROM `tabWithdrawal Slip` WHERE name=%s FOR UPDATE",
                        (withdrawal_slip,),as_dict=True)
    if len(slips)!=1:
        raise ReturnPolicyError("Original Withdrawal Slip missing.")
    rows=frappe.db.sql(
        "SELECT d.name AS row_name,s.name AS voucher FROM `tabStock Entry` s "
        "JOIN `tabStock Entry Detail` d ON d.parent=s.name AND d.parenttype='Stock Entry' "
        "WHERE s.withdrawal_slip=%s AND s.docstatus=1 AND s.purpose='Material Issue' FOR UPDATE",
        (withdrawal_slip,),as_dict=True)
    if len(rows)!=1:
        raise ReturnPolicyError("Exactly one submitted original issue row is required.")
    return rows[0].voucher,rows[0].row_name


def _quantity(value):
    if type(value) is int:
        return value
    if isinstance(value,str) and re.fullmatch(r"[1-9][0-9]{0,9}",value):
        return int(value)
    raise ReturnPolicyError("Return quantity must be a positive whole number.")


@frappe.whitelist(methods=["POST"])
def get_return_context(withdrawal_slip):
    try:
        voucher,row=_source_names(withdrawal_slip)
        source=prepare_return_source(withdrawal_slip,voucher,row,allow_history=True)
        quantity,cost=_read_return_history(source)
        records=frappe.db.sql(
            "SELECT r.name,r.returned_qty,r.returned_cost_cents,r.returned_by,r.receipt,"
            "v.name AS reversal FROM `tabCCPC Material Return` r "
            "LEFT JOIN `tabCCPC Material Return Reversal` v ON v.material_return=r.name "
            "WHERE r.original_issue=%s ORDER BY r.creation,r.name FOR UPDATE",
            (voucher,),as_dict=True)
        return dict(item_code=source.item,issued_qty=source.quantity,returned_qty=quantity,
            remaining_qty=source.quantity-quantity,unit_cost_cents=source.cost_cents//source.quantity,
            records=[dict(name=r.name,quantity=r.returned_qty,cost_cents=r.returned_cost_cents,
                receipt=r.receipt,reversed=bool(r.reversal),
                can_reverse=not r.reversal and r.returned_by!=frappe.session.user) for r in records])
    except ReturnPolicyError as exc:
        frappe.throw(str(exc),frappe.ValidationError)


@frappe.whitelist(methods=["POST"])
def submit_return(withdrawal_slip, requested_qty, request_id):
    try:
        qty=_quantity(requested_qty)
        voucher,row=_source_names(withdrawal_slip)
        name=post_return(withdrawal_slip,voucher,row,qty,request_id)
        return dict(name=name,submitted=1)
    except ReturnPolicyError as exc:
        frappe.throw(str(exc),frappe.ValidationError)


@frappe.whitelist(methods=["POST"])
def submit_reversal(withdrawal_slip, material_return, request_id, reason):
    try:
        voucher,row=_source_names(withdrawal_slip)
        name=reverse_return(withdrawal_slip,voucher,row,material_return,request_id,reason)
        return dict(name=name,submitted=1)
    except ReturnPolicyError as exc:
        frappe.throw(str(exc),frappe.ValidationError)

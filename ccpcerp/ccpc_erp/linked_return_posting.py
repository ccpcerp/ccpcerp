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


def _verify_compensation(voucher, source, quantity, cost):
    """Use current locked ledger rows; never force a Material Issue valuation."""
    headers = frappe.db.sql(
        "SELECT name,docstatus,purpose,company,withdrawal_slip,department FROM `tabStock Entry` "
        "WHERE name=%s FOR UPDATE",(voucher,),as_dict=True)
    _require(len(headers)==1,"Return reversal voucher missing.")
    header=headers[0]
    _require(header.docstatus==1 and header.purpose=="Material Issue"
             and header.company==source.company and not header.withdrawal_slip
             and header.department==source.department,"Return reversal voucher mismatch.")
    rows=frappe.db.sql(
        "SELECT name,item_code,s_warehouse,t_warehouse,transfer_qty,expense_account,cost_center,department "
        "FROM `tabStock Entry Detail` WHERE parent=%s AND parenttype='Stock Entry' FOR UPDATE",
        (voucher,),as_dict=True)
    _require(len(rows)==1,"Return reversal requires one detail row.")
    row=rows[0]
    _require(row.item_code==source.item and row.s_warehouse==source.warehouse and not row.t_warehouse
             and _integer(row.transfer_qty)==quantity and row.expense_account==source.expense_account
             and row.cost_center==source.cost_center and row.department==source.department,
             "Return reversal detail mismatch.")
    sle=frappe.db.sql(
        "SELECT item_code,warehouse,company,actual_qty,stock_value_difference,voucher_detail_no "
        "FROM `tabStock Ledger Entry` WHERE voucher_type='Stock Entry' AND voucher_no=%s "
        "AND is_cancelled=0 FOR UPDATE",(voucher,),as_dict=True)
    _require(len(sle)==1 and sle[0].voucher_detail_no==row.name and sle[0].item_code==source.item
             and sle[0].warehouse==source.warehouse and sle[0].company==source.company
             and -_integer(sle[0].actual_qty)==quantity
             and -_integer(sle[0].stock_value_difference,100)==cost,
             "Native reversal cost differs from original returned cost or stock evidence mismatches.")
    gl=frappe.db.sql(
        "SELECT account,company,department,cost_center,debit,credit FROM `tabGL Entry` "
        "WHERE voucher_type='Stock Entry' AND voucher_no=%s AND is_cancelled=0 FOR UPDATE",
        (voucher,),as_dict=True)
    _require(gl and all(g.company==source.company for g in gl)
             and sum(_integer(g.debit,100) for g in gl)==cost
             and sum(_integer(g.credit,100) for g in gl)==cost,"Return reversal GL totals mismatch.")
    expenses=[g for g in gl if g.account==source.expense_account]
    _require(expenses and all(g.department==source.department and g.cost_center==source.cost_center for g in expenses)
             and sum(_integer(g.debit,100)-_integer(g.credit,100) for g in expenses)==cost,
             "Return reversal Department expense mismatch.")
    return row.name


def _read_return_history(source):
    """Called only while original slip and source rows are locked.

    Reconcile every immutable record against its actual submitted receipt and
    active ledgers. Reject missing, unrelated or inconsistent evidence.
    """
    records = frappe.db.sql(
        "SELECT * FROM `tabCCPC Material Return` WHERE original_issue=%s OR withdrawal_slip=%s "
        "ORDER BY name FOR UPDATE",(source.voucher,source.slip),as_dict=True)
    reversals=frappe.db.sql(
        "SELECT * FROM `tabCCPC Material Return Reversal` WHERE original_issue=%s OR withdrawal_slip=%s "
        "OR material_return IN (SELECT name FROM `tabCCPC Material Return` "
        "WHERE original_issue=%s OR withdrawal_slip=%s) ORDER BY name FOR UPDATE",
        (source.voucher,source.slip,source.voucher,source.slip),as_dict=True)
    reversed_by_record={}
    for rev in reversals:
        _require(rev.material_return not in reversed_by_record,"Duplicate reversal evidence.")
        reversed_by_record[rev.material_return]=rev
    quantity = cost = 0
    seen = set()
    events=[]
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
            returned_qty=0,returned_cost_cents=0,requested_qty=prior_qty)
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
        events.append((record.creation,0,record.name,prior_qty,prior_cost))
        rev=reversed_by_record.pop(record.name,None)
        if rev:
            _require(rev.name==rev.request_id and rev.withdrawal_slip==source.slip
                     and rev.original_issue==source.voucher and rev.company==source.company
                     and rev.compensation and rev.compensation not in seen and rev.creation>=record.creation
                     and rev.reversed_by and rev.reversed_by!=record.returned_by and (rev.reason or "").strip()
                     and _integer(rev.reversed_qty)==prior_qty
                     and _integer(rev.reversed_cost_cents)==prior_cost,
                     "Return reversal provenance mismatch.")
            seen.add(rev.compensation)
            _require(_verify_compensation(rev.compensation,source,prior_qty,prior_cost)==rev.compensation_row,
                     "Return reversal row mismatch.")
            events.append((rev.creation,1,rev.name,-prior_qty,-prior_cost))
    _require(not reversed_by_record,"Return reversal without matching original return.")
    for _,_,_,delta_qty,delta_cost in sorted(events):
        quantity+=delta_qty
        cost+=delta_cost
        _require(0<=quantity<=source.quantity and 0<=cost<=source.cost_cents
                 and cost*source.quantity==quantity*source.cost_cents,
                 "Historical net return quantity or cost exceeds source.")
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


def reverse_return(slip_name, voucher, row_name, material_return, request_id, reason):
    """Compensating issue, full reversal of one receipt; caller owns rollback.

    Original receipt and issue stay submitted. Only equal native valuation is
    supported. A named Company-authorized Stockroom actor different from the
    return actor must provide a reason. No public endpoint or internal commit.
    """
    _require(isinstance(request_id,str) and re.fullmatch(r"[a-z0-9][a-z0-9-]{7,79}",request_id),
             "A canonical unique reversal request identifier is required.")
    _require(isinstance(reason,str) and 1<=len(reason.strip())<=500,
             "A reversal reason is required (maximum 500 characters).")
    source=prepare_return_source(slip_name,voucher,row_name,allow_history=True)
    quantity,cost=_read_return_history(source)
    records=frappe.db.sql(
        "SELECT * FROM `tabCCPC Material Return` WHERE name=%s AND original_issue=%s "
        "AND withdrawal_slip=%s FOR UPDATE",(material_return,voucher,slip_name),as_dict=True)
    _require(len(records)==1,"Original return evidence missing.")
    record=records[0]
    _require(record.returned_by!=frappe.session.user,"A different authorized employee must reverse a return.")
    existing=frappe.db.sql(
        "SELECT name FROM `tabCCPC Material Return Reversal` WHERE material_return=%s OR request_id=%s FOR UPDATE",
        (material_return,request_id),as_dict=True)
    _require(not existing,"Return already reversed or reversal request identifier already used.")
    qty=_integer(record.returned_qty)
    cents=_integer(record.returned_cost_cents)
    _require(0<qty<=quantity and 0<cents<=cost,"Reversal exceeds active returned quantity or cost.")
    # ERPNext derives outgoing valuation from the actual stock ledger; never
    # override the rate to make an accounting mismatch look correct.
    compensation=frappe.get_doc(dict(doctype="Stock Entry",stock_entry_type="Material Issue",
        purpose="Material Issue",company=source.company,department=source.department,
        remarks="Controlled CCPC material return reversal: "+request_id,
        items=[dict(item_code=source.item,s_warehouse=source.warehouse,qty=qty,
                    expense_account=source.expense_account,cost_center=source.cost_center,department=source.department)]))
    compensation.flags.ignore_permissions=True
    compensation.insert(ignore_permissions=True)
    compensation.submit()
    detail=_verify_compensation(compensation.name,source,qty,cents)
    reversal=frappe.get_doc(dict(doctype="CCPC Material Return Reversal",request_id=request_id,
        material_return=record.name,withdrawal_slip=source.slip,original_issue=source.voucher,
        company=source.company,compensation=compensation.name,compensation_row=detail,
        reversed_qty=qty,reversed_cost_cents=cents,reversed_by=frappe.session.user,
        reversed_at=now_datetime(),reason=reason.strip()))
    previous=getattr(frappe.flags,"ccpc_return_reversal_writer",None)
    try:
        frappe.flags.ccpc_return_reversal_writer=reversal
        reversal.insert(ignore_permissions=True)
    finally:
        frappe.flags.ccpc_return_reversal_writer=previous
    child=frappe.db.get_value("Stock Entry Detail",source.row,"withdrawal_slip_item")
    frappe.db.set_value("Withdrawal Slip Item",child,"returned_qty",quantity-qty,update_modified=False)
    sync_withdrawal_slip_issue_status_for_name(source.slip)
    totals=frappe.db.get_value("Withdrawal Slip Item",child,["issued_qty","returned_qty","net_used_qty"],as_dict=True)
    _require(_integer(totals.issued_qty)==source.quantity and _integer(totals.returned_qty)==quantity-qty
             and _integer(totals.net_used_qty)==source.quantity-quantity+qty,
             "Return reversal tracking mismatch.")
    _require(_read_return_history(source)==(quantity-qty,cost-cents),
             "Return reversal history reconciliation failed.")
    return reversal.name


def protect_return_voucher(doc, method=None):
    """No cancellation or submitted edits of either voucher with active return evidence."""
    if doc.purpose not in ("Material Issue","Material Receipt"):
        return
    if doc.purpose == "Material Issue" and doc.get("withdrawal_slip"):
        frappe.db.sql("SELECT name FROM `tabWithdrawal Slip` WHERE name=%s FOR UPDATE",(doc.withdrawal_slip,))
    if doc.purpose == "Material Issue":
        claims = frappe.db.sql(
            "SELECT name FROM `tabIntercompany Material Billing Item` "
            "WHERE stock_entry=%s ORDER BY name FOR UPDATE",(doc.name,),as_dict=True)
        if claims:
            frappe.throw("Billing source claim exists; cancelling or editing this issue is not supported.")
    records = frappe.db.sql(
        "SELECT name FROM `tabCCPC Material Return` WHERE original_issue=%s OR receipt=%s FOR UPDATE",
        (doc.name,doc.name),as_dict=True)
    reversals=frappe.db.sql(
        "SELECT name FROM `tabCCPC Material Return Reversal` WHERE compensation=%s FOR UPDATE",
        (doc.name,),as_dict=True)
    if records or reversals:
        frappe.throw("Material return evidence exists; cancelling or editing this voucher is not supported.")

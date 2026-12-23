"""Narrow review candidate: reconcile latest plain Moving Average issue cancellation.

Only a single ordinary stock row with a remaining active ledger is supported.
Backdated, multi-row, batch/serial and zero-stock cases remain outside this
candidate. No commits, quantity edits, ledger writes or global repair.
"""
import frappe
from frappe.utils import flt
from erpnext.stock.utils import get_valuation_method


def reconcile_latest_issue_bin(doc, method=None):
    if doc.docstatus != 2 or doc.purpose != "Material Issue" or len(doc.items) != 1:
        return
    row = doc.items[0]
    if not row.s_warehouse or row.t_warehouse or not row.item_code:
        return
    if get_valuation_method(row.item_code, doc.company) != "Moving Average":
        return
    item = frappe.db.get_value("Item", row.item_code,
                               ["is_stock_item", "has_serial_no", "has_batch_no"], as_dict=True)
    if not item or not item.is_stock_item or item.has_serial_no or item.has_batch_no:
        return
    # The native cancellation has already updated/locked this Bin in this
    # transaction. Current locking reads avoid stale transaction snapshots.
    bins = frappe.db.sql(
        "SELECT name,actual_qty,valuation_rate,stock_value FROM `tabBin` "
        "WHERE item_code=%s AND warehouse=%s FOR UPDATE",
        (row.item_code, row.s_warehouse), as_dict=True,
    )
    if len(bins) != 1:
        frappe.throw("Expected exactly one Bin for cancelled Material Issue.")
    original = frappe.db.sql(
        "SELECT posting_datetime,creation FROM `tabStock Ledger Entry` "
        "WHERE voucher_type='Stock Entry' AND voucher_no=%s AND voucher_detail_no=%s "
        "AND item_code=%s AND warehouse=%s AND company=%s AND is_cancelled=1 "
        "AND actual_qty<0 FOR UPDATE",
        (doc.name,row.name,row.item_code,row.s_warehouse,doc.company),as_dict=True,
    )
    if len(original) != 1:
        return
    active = frappe.db.sql(
        "SELECT posting_datetime,creation,qty_after_transaction,valuation_rate,stock_value "
        "FROM `tabStock Ledger Entry` WHERE item_code=%s AND warehouse=%s "
        "AND company=%s AND is_cancelled=0 "
        "ORDER BY posting_datetime DESC,creation DESC,name DESC LIMIT 1 FOR UPDATE",
        (row.item_code,row.s_warehouse,doc.company),as_dict=True,
    )
    if len(active) != 1:
        return
    last = active[0]
    source = original[0]
    if (last.posting_datetime,last.creation) >= (source.posting_datetime,source.creation):
        return  # Future/backdated ledger processing is not covered by this candidate.
    if flt(last.qty_after_transaction) <= 0:
        return
    current = bins[0]
    if current.actual_qty != last.qty_after_transaction or current.valuation_rate != last.valuation_rate:
        frappe.throw("Cancelled Material Issue Bin quantity/rate differs from the active Stock Ledger.")
    if current.stock_value != last.stock_value:
        # Only the stale cached value is repaired, from the locked authoritative
        # active SLE; no recomputed cost, no unrelated reservation fields.
        frappe.db.set_value("Bin",current.name,"stock_value",last.stock_value)

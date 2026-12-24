"""Serialize native Payment Entry submissions with protected billing corrections.

Only linked review invoices are affected. No internal commit and no alteration of
ordinary native payment allocation rules. Journal Entry settlement uses the same locks; submitted allocation rewrites
and unreconciliation are held for separate review. Repost paths remain pending.
"""
from collections import defaultdict

import frappe

from ccpcerp.ccpc_erp.linked_return_source import _integer


def lock_review_payment_allocations(doc, method=None):
    if doc.docstatus!=1 or doc._action!="submit":
        return
    if not frappe.db.table_exists("Intercompany Material Billing Batch"):
        return
    fields={"Sales Invoice":"sales_invoice","Purchase Invoice":"purchase_invoice"}
    allocations=defaultdict(list)
    for row in doc.get("references",[]):
        if row.reference_doctype in fields and row.reference_name and row.allocated_amount:
            allocations[(row.reference_doctype,row.reference_name)].append(row.allocated_amount)
    _lock_allocations(doc,allocations)


def lock_review_journal_allocations(doc, method=None):
    if doc.docstatus!=1 or doc._action!="submit":
        return
    if not frappe.db.table_exists("Intercompany Material Billing Batch"):
        return
    allocations=defaultdict(list)
    for row in doc.get("accounts",[]):
        if row.reference_type not in ("Sales Invoice","Purchase Invoice") or not row.reference_name:
            continue
        sales=row.reference_type=="Sales Invoice"
        amount=row.credit_in_account_currency if sales else row.debit_in_account_currency
        opposite=row.debit_in_account_currency if sales else row.credit_in_account_currency
        # Only positive settlement allocations in the bounded review scope.
        valid=(doc.voucher_type in ("Journal Entry","Bank Entry","Cash Entry")
               and not opposite and not doc.multi_currency)
        allocations[(row.reference_type,row.reference_name)].append(amount if valid else 0)
    _lock_allocations(doc,allocations,journal=True)


def _lock_allocations(doc,allocations,*,journal=False):
    fields={"Sales Invoice":"sales_invoice","Purchase Invoice":"purchase_invoice"}
    for (doctype,name),amounts in sorted(allocations.items()):
        batch,note=_protected_links(doctype,name)
        if not batch and not note:
            continue
        # Same invoice row used by correction preflight; locking read is
        # authoritative even if native validation used an earlier snapshot.
        rows=frappe.db.sql("SELECT docstatus,company,outstanding_amount FROM "+chr(96)+"tab"+doctype+chr(96)+
                           " WHERE name=%s FOR UPDATE",(name,),as_dict=True)
        if note:
            frappe.throw("Direct payment allocation to a protected correction note requires separate review.",frappe.ValidationError)
        cents=[_integer(amount,100) for amount in amounts]
        if (len(rows)!=1 or rows[0].docstatus!=1 or rows[0].company!=doc.company
                or any(amount<=0 for amount in cents)
                or sum(cents)>_integer(rows[0].outstanding_amount,100)):
            frappe.throw(("Protected billing journal" if journal else "Protected billing payment")+
                         " exceeds current outstanding or has invalid allocation.",frappe.ValidationError)


def _protected_links(doctype,name):
    fields={"Sales Invoice":"sales_invoice","Purchase Invoice":"purchase_invoice"}
    if doctype not in fields or not name or not frappe.db.table_exists("Intercompany Material Billing Batch"):
        return None,None
    batch=frappe.db.get_value("Intercompany Material Billing Batch",{fields[doctype]:name},"name")
    note_field="credit_note" if doctype=="Sales Invoice" else "debit_note"
    note=None
    if frappe.db.table_exists("CCPC Billing Correction Request") and frappe.db.has_column("CCPC Billing Correction Request",note_field):
        note=frappe.db.get_value("CCPC Billing Correction Request",{note_field:name},"name")
    return batch,note


def _reject_reconciliation(references):
    for doctype,name in sorted(set((dt,nm) for dt,nm in references if dt in ("Sales Invoice","Purchase Invoice") and nm)):
        if any(_protected_links(doctype,name)):
            frappe.throw("Reconciliation or allocation rewrite of a protected billing invoice requires separate review.",frappe.ValidationError)


def protect_submitted_allocations(doc, method=None):
    """Native reconciliation saves submitted PE/JE before rewriting PLE.

    Review both stored and incoming references, including removal. Do not
    trust reconciliation flags supplied by callers. Ordinary direct submit
    and cancellation keep their separate native lifecycle.
    """
    if doc.docstatus!=1 or doc._action!="update_after_submit":
        return
    references=[]
    for source in (doc.get_doc_before_save(),doc):
        if not source:
            continue
        if doc.doctype=="Payment Entry":
            references.extend((row.reference_doctype,row.reference_name) for row in source.get("references",[]))
        elif doc.doctype=="Journal Entry":
            references.extend((row.reference_type,row.reference_name) for row in source.get("accounts",[]))
    _reject_reconciliation(references)


def protect_unreconciliation(doc, method=None):
    if doc.docstatus!=1 or doc._action!="submit":
        return
    references=[(doc.voucher_type,doc.voucher_no)]
    references.extend((row.reference_doctype,row.reference_name) for row in doc.get("allocations",[]))
    _reject_reconciliation(references)

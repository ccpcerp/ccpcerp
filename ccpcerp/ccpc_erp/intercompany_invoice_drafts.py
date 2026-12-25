"""Controlled paired invoice drafts; no GL posting or tax policy activation."""
from uuid import uuid4

import frappe
from frappe.utils import getdate, now_datetime

from ccpcerp.ccpc_erp.intercompany_billing_authority import (
    CHECKER_ROLE, require_billing_actor, require_distinct_billing_review,
)
from ccpcerp.ccpc_erp.intercompany_batch_prepare import BATCH, _scope, _rows, _validate_rows
from ccpcerp.ccpc_erp.intercompany_batch_approval import approval_digest
from ccpcerp.ccpc_erp.linked_return_source import _integer, _require


def _approved(name, *, existing_pair=False, correction=False):
    initial=frappe.db.get_value(BATCH,name,["issuing_company","requesting_company","billing_month"],as_dict=True)
    _require(initial is not None,"Monthly billing batch missing.")
    issuing,requesting=initial.issuing_company,initial.requesting_company
    checker=require_billing_actor(CHECKER_ROLE,issuing,requesting)
    pairs=frappe.conf.get("ccpc_intercompany_invoice_draft_review_pairs")
    if type(pairs) is not list or [issuing,requesting] not in pairs:
        frappe.throw("Paired invoice draft review is disabled for this Company pair.",frappe.PermissionError)
    start,end,key=_scope(issuing,requesting,initial.billing_month,claimed_batch=name)
    doc=frappe.get_doc(BATCH,name,for_update=True)
    _require((doc.issuing_company,doc.requesting_company,getdate(doc.billing_month))==(issuing,requesting,start)
             and doc.review_scope_key==key and getdate(doc.period_start)==start
             and getdate(doc.period_end)==end,"Persisted monthly billing scope mismatch.")
    _require(doc.status==("Invoiced" if correction else "Approved") and doc.docstatus==0 and doc.approved_by==checker
             and doc.finalized_by==checker and doc.approved_on and doc.finalized_on==doc.approved_on,
             "Approved batch and original Finance checker required.")
    require_distinct_billing_review(doc.owner,checker)
    _require(getdate(now_datetime())>end and getdate(doc.approved_on)>end,
             "Billing month must end before invoice preparation.")
    if existing_pair:
        _require(bool(doc.sales_invoice and doc.purchase_invoice),"Complete paired invoice drafts required.")
    else:
        _require(not doc.sales_invoice and not doc.purchase_invoice,"Paired invoices already exist.")
    expected=_rows(issuing,requesting,start,end,claimed_batch=name)
    _validate_rows(doc,expected)
    total=sum(_integer(row["frozen_basic_amount"],100) for row in expected)
    _require(_integer(doc.line_count)==len(expected) and _integer(doc.total_amount,100)==total,
             "Persisted draft totals mismatch.")
    _require(doc.review_approval_digest==approval_digest(name,key,doc.owner,checker,doc.approved_on,total,expected),
             "Approved billing evidence fingerprint mismatch.")
    return doc,total


def _defaults(doc,company):
    defaults=doc._get_company_invoice_defaults(company)
    _require(defaults.currency=="PHP","Invoice review requires PHP.")
    for account in sorted((defaults.receivable_account,defaults.payable_account,
                           defaults.expense_account,defaults.income_account)):
        rows=frappe.db.sql("SELECT name,company,disabled,is_group,account_currency FROM `tabAccount` WHERE name=%s FOR UPDATE",
                           (account,),as_dict=True)
        _require(len(rows)==1 and rows[0].name==account and rows[0].company==company
                 and not rows[0].disabled and not rows[0].is_group and rows[0].account_currency=="PHP",
                 "Invoice Account is not an enabled PHP ledger.")
    centers=frappe.db.sql("SELECT name,company,disabled,is_group FROM `tabCost Center` WHERE name=%s FOR UPDATE",
                          (defaults.cost_center,),as_dict=True)
    _require(len(centers)==1 and centers[0].company==company and not centers[0].disabled and not centers[0].is_group,
             "Invoice Cost Center is not eligible.")
    return defaults


def _party(doc,kind,represented,transacting,account):
    field="is_internal_customer" if kind=="Customer" else "is_internal_supplier"
    rows=frappe.db.sql("SELECT name FROM "+chr(96)+"tab"+kind+chr(96)+
                       " WHERE "+field+"=1 AND represents_company=%s AND disabled=0 ORDER BY name FOR UPDATE",
                       (represented,),as_dict=True)
    _require(len(rows)==1,"Exactly one enabled internal invoice party required.")
    party=frappe.get_doc(kind,rows[0].name,for_update=True)
    _require(any(row.company==transacting for row in party.get("companies",[])),
             "Internal party does not permit transacting Company.")
    accounts=[row for row in party.get("accounts",[]) if row.company==transacting]
    _require(len(accounts)==1 and accounts[0].account==account,"Internal party account mismatch.")
    party.check_permission("read")
    return party.name


def _recharge_item(batch):
    """Resolve explicit non-stock recharge masters by source stock UOM.

    The legacy single Item remains valid for homogeneous batches. A mapping
    is mutually exclusive with the legacy setting, never an automatic fallback.
    All quantities and rates remain in the source UOM at conversion factor 1.
    """
    code=frappe.conf.get("ccpc_intercompany_recharge_review_item")
    configured=frappe.conf.get("ccpc_intercompany_recharge_review_items_by_uom")
    units={row.stock_uom for row in batch.items}
    _require(bool(units) and all(isinstance(u,str) and u and u==u.strip() for u in units),
             "Original material source UOM is required.")
    if configured is None:
        _require(isinstance(code,str) and bool(code) and code==code.strip(),
                 "Explicit non-stock recharge Item is required.")
        mapping={u:code for u in units}
    else:
        _require(not code,"Configure either a single recharge Item or a UOM mapping, not both.")
        _require(type(configured) is dict and bool(configured)
                 and all(isinstance(u,str) and u and u==u.strip() and
                         isinstance(c,str) and c and c==c.strip() for u,c in configured.items()),
                 "Invalid explicit recharge Item UOM mapping.")
        _require(units.issubset(configured),"Explicit recharge Item required for every source UOM.")
        mapping={u:configured[u] for u in units}
        _require(len(set(mapping.values()))==len(mapping),"Distinct recharge Items required for different UOMs.")
    masters={}
    for item in sorted(set(mapping.values())):
        rows=frappe.db.sql(
            "SELECT name,stock_uom,disabled,is_stock_item,is_fixed_asset,is_sales_item,is_purchase_item,"
            "has_serial_no,has_batch_no FROM `tabItem` WHERE name=%s FOR UPDATE",
            (item,),as_dict=True)
        _require(len(rows)==1 and rows[0].name==item and not any(rows[0].get(field) for field in
                 ("disabled","is_stock_item","is_fixed_asset","has_serial_no","has_batch_no"))
                 and rows[0].is_sales_item and rows[0].is_purchase_item,
                 "Recharge Item must be an enabled non-stock sales and purchase Item.")
        masters[item]=rows[0]
        frappe.get_doc("Item",item).check_permission("read")
    _require(all(row.stock_uom==masters[mapping[row.stock_uom]].stock_uom
                 and row.item_code!=mapping[row.stock_uom] for row in batch.items),
             "Recharge Item UOM must match every original material source.")
    return mapping


def _description(source):
    from html import escape
    return escape("Material recharge | Item: "+source.item_code+
                  " | Withdrawal Slip: "+source.withdrawal_slip+
                  " | Stock Entry: "+source.stock_entry+
                  " | Source row: "+source.stock_entry_detail)


def _apply_recharge(batch,invoice,code):
    _require(len(invoice.items)==len(batch.items),"Generated invoice source count mismatch.")
    for row,source in zip(invoice.items,batch.items):
        row.item_code=code[source.stock_uom]
        row.description=_description(source)


def _check_invoice(batch,invoice,defaults,total,party,code,*,submitted=False):
    sales=invoice.doctype=="Sales Invoice"
    if submitted:
        _require(invoice.docstatus==1 and not invoice.update_stock,"Submitted non-stock invoice required.")
    else:
        batch._validate_generated_invoice(invoice)
    _require(invoice.company==(batch.issuing_company if sales else batch.requesting_company)
             and invoice.get("customer" if sales else "supplier")==party
             and invoice.get("debit_to" if sales else "credit_to")==
                 (defaults.receivable_account if sales else defaults.payable_account)
             and invoice.currency=="PHP" and _integer(invoice.conversion_rate,100)==100
             and getdate(invoice.posting_date)==getdate(batch.period_end)
             and not invoice.get("is_return") and not invoice.get("is_paid")
             and not invoice.get("taxes") and not invoice.get("advances") and not invoice.get("payments")
             and not invoice.get("taxes_and_charges"),"Generated invoice header mismatch.")
    for field in ("net_total","grand_total","base_net_total","base_grand_total"):
        _require(_integer(invoice.get(field),100)==total,"Generated invoice total mismatch: "+field)
    _require(len(invoice.items)==len(batch.items),"Generated invoice source count mismatch.")
    for row,source in zip(invoice.items,batch.items):
        checks={
            "recharge_item":row.item_code==code[source.stock_uom],
            "source_description":row.description==_description(source),
            "uom":row.uom==source.stock_uom,
            "quantity":_integer(row.qty,1000)==_integer(source.quantity,1000),
            "conversion_factor":_integer(row.conversion_factor,100)==100,
            "rate":_integer(row.rate,100)==_integer(source.frozen_basic_rate,100),
            "net_amount":_integer(row.net_amount,100)==_integer(source.frozen_basic_amount,100),
            "account":row.get("income_account" if sales else "expense_account")==
                (defaults.income_account if sales else defaults.expense_account),
            "cost_center":row.cost_center==defaults.cost_center,
            "department":sales or row.department==source.requesting_department,
        }
        # Fixed field labels only. Never print master names or financial data.
        for field,ok in checks.items():
            _require(ok,"Generated invoice row mismatch: "+field)


def create_paired_invoice_drafts(name):
    """Generate two protected native drafts in one caller-owned transaction."""
    batch,total=_approved(name)
    code=_recharge_item(batch)
    issuer=_defaults(batch,batch.issuing_company)
    buyer=_defaults(batch,batch.requesting_company)
    customer=_party(batch,"Customer",batch.requesting_company,batch.issuing_company,issuer.receivable_account)
    supplier=_party(batch,"Supplier",batch.issuing_company,batch.requesting_company,buyer.payable_account)
    savepoint="ccpc_draft_pair_"+uuid4().hex
    frappe.db.savepoint(savepoint)
    try:
        sales=batch._build_sales_invoice(customer,issuer)
        _apply_recharge(batch,sales,code)
        sales.set_posting_time=1
        sales.insert(ignore_permissions=True)
        _check_invoice(batch,sales,issuer,total,customer,code)
        purchase=batch._build_purchase_invoice(supplier,buyer,sales.name)
        _apply_recharge(batch,purchase,code)
        purchase.set_posting_time=1
        purchase.insert(ignore_permissions=True)
        _check_invoice(batch,purchase,buyer,total,supplier,code)
        sales.inter_company_invoice_reference=purchase.name
        sales.save(ignore_permissions=True)
        _check_invoice(batch,sales,issuer,total,customer,code)
        _require(sales.inter_company_invoice_reference==purchase.name
                 and purchase.inter_company_invoice_reference==sales.name,"Invoice reciprocal link mismatch.")
        frappe.db.set_value(BATCH,name,dict(sales_invoice=sales.name,purchase_invoice=purchase.name))
        frappe.clear_document_cache(BATCH,name)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        frappe.clear_document_cache(BATCH,name)
        raise
    return dict(sales_invoice=sales.name,purchase_invoice=purchase.name)


_POST_PAIR_TOKEN = object()
_CORRECTION_DRAFT_TOKEN = object()
_CORRECTION_POST_TOKEN = object()


def protect_review_invoice(doc, method=None, *args, **kwargs):
    """Block ordinary mutation/submission of generated review drafts."""
    field={"Sales Invoice":"sales_invoice","Purchase Invoice":"purchase_invoice"}.get(doc.doctype)
    if not field or not doc.name:
        return
    rows=frappe.db.sql("SELECT name FROM `tabIntercompany Material Billing Batch` WHERE "+
                      field+"=%s ORDER BY name FOR UPDATE",(doc.name,),as_dict=True)
    # Protect a persisted correction note even if its caller clears return_against.
    # During pre-schema review/upgrade the original invoice guard still applies.
    if frappe.db.table_exists("CCPC Billing Correction Request"):
        note_field="credit_note" if doc.doctype=="Sales Invoice" else "debit_note"
        if frappe.db.has_column("CCPC Billing Correction Request",note_field):
            notes=frappe.db.sql("SELECT name,status,sales_invoice,purchase_invoice FROM `tabCCPC Billing Correction Request` WHERE "+
                                note_field+"=%s ORDER BY name FOR UPDATE",(doc.name,),as_dict=True)
            if notes:
                if (len(notes)==1 and notes[0].status=="Drafted"
                        and doc.flags.get("_ccpc_correction_post_token") is _CORRECTION_POST_TOKEN
                        and doc.flags.get("_ccpc_correction_post_request")==notes[0].name
                        and doc.return_against==notes[0].get(field) and doc.is_return and not doc.update_stock
                        and not doc.get("inter_company_invoice_reference")
                        and doc.docstatus==1 and doc._action=="submit"
                        and method in ("before_validate","before_submit")):
                    return
                frappe.throw("Paired correction note is protected.",frappe.PermissionError)
            for linked,linked_field in ((doc.get("return_against"),note_field),
                    (doc.get("inter_company_invoice_reference"),"debit_note" if note_field=="credit_note" else "credit_note")):
                if linked and frappe.db.has_column("CCPC Billing Correction Request",linked_field):
                    protected_note=frappe.db.sql("SELECT name FROM `tabCCPC Billing Correction Request` WHERE "+
                        linked_field+"=%s ORDER BY name FOR UPDATE",(linked,))
                    if protected_note:
                        frappe.throw("External adjustment against a paired correction note is disabled.",frappe.PermissionError)
    # Native return invoices and external intercompany mapping must not
    # create an untracked adjustment against a protected original. This
    # check is independent of the site review opt-in.
    against=doc.get("return_against")
    if against:
        protected=frappe.db.sql("SELECT name FROM `tabIntercompany Material Billing Batch` WHERE "+
                                field+"=%s ORDER BY name FOR UPDATE",(against,),as_dict=True)
        if protected:
            if (len(protected)==1 and doc.flags.get("_ccpc_correction_draft_token") is _CORRECTION_DRAFT_TOKEN
                    and doc.flags.get("_ccpc_correction_original")==against
                    and doc.is_new() and doc.docstatus==0 and doc.get("is_return")
                    and not doc.get("update_stock") and not doc.get("inter_company_invoice_reference")
                    and method=="before_validate"):
                return
            frappe.throw("Direct return against a paired billing invoice is disabled; use controlled correction.",
                         frappe.PermissionError)
    reference=doc.get("inter_company_invoice_reference")
    if reference and not rows:
        opposite="purchase_invoice" if doc.doctype=="Sales Invoice" else "sales_invoice"
        protected=frappe.db.sql("SELECT name FROM `tabIntercompany Material Billing Batch` WHERE "+
                                opposite+"=%s ORDER BY name FOR UPDATE",(reference,),as_dict=True)
        if protected:
            frappe.throw("External mapping against a paired billing invoice is disabled.",
                         frappe.PermissionError)
    if rows:
        # Only the internal posting service may authorize this exact object
        # during its native submit lifecycle. No JSON/client flag can match.
        if (len(rows)==1 and doc.flags.get("_ccpc_pair_submit_token") is _POST_PAIR_TOKEN
                and doc.flags.get("_ccpc_pair_submit_batch")==rows[0].name
                and doc.docstatus==1 and doc._action=="submit"
                and method in ("before_validate","before_submit")):
            return
        frappe.throw("Paired review invoice is protected; posting and correction require a separate reviewed service.",
                     frappe.PermissionError)

"""Prepare native paired credit/debit drafts only; no financial posting."""
from uuid import uuid4

import frappe
from frappe.utils import flt, getdate, get_datetime, nowdate
from frappe.model.mapper import map_doc, map_child_doc

from ccpcerp.ccpc_erp.intercompany_billing_correction import _read_billing_correction_context
from ccpcerp.ccpc_erp.intercompany_correction_request import REQUEST, _check_indexes, _request_digest, _digest
from ccpcerp.ccpc_erp.intercompany_billing_authority import require_distinct_billing_review
from ccpcerp.ccpc_erp.intercompany_invoice_drafts import _CORRECTION_DRAFT_TOKEN
from ccpcerp.ccpc_erp.linked_return_source import _integer, _require


def _approved_request(name, *, posting=False):
    initial=frappe.db.get_value(REQUEST,name,["billing_batch","credit_note","debit_note"],as_dict=True)
    _require(bool(initial),"Billing correction request missing.")
    if posting:
        _require(initial.credit_note and initial.debit_note,"Complete correction drafts required.")
    pair={"Sales Invoice":initial.credit_note,"Purchase Invoice":initial.debit_note} if posting else None
    context=_read_billing_correction_context(initial.billing_batch,draft_pair=pair)
    checker=frappe.session.user
    pairs=frappe.conf.get("ccpc_intercompany_correction_draft_review_pairs")
    if type(pairs) is not list or [context["issuing_company"],context["requesting_company"]] not in pairs:
        frappe.throw("Correction draft review is disabled for this Company pair.",frappe.PermissionError)
    _check_indexes()
    indexes=frappe.db.sql("SHOW INDEX FROM `tabCCPC Billing Correction Request`",as_dict=True)
    for field in ("credit_note","debit_note"):
        names={r.Key_name for r in indexes if r.Column_name==field and int(r.Non_unique)==0
               and int(r.Seq_in_index)==1 and r.Sub_part is None}
        _require(any(sum(r.Key_name==key for r in indexes)==1 for key in names),
                 "Required unique correction note index is missing: "+field)
    doc=frappe.get_doc(REQUEST,name,for_update=True)
    _require(doc.status==("Drafted" if posting else "Approved") and doc.docstatus==0
             and ((doc.credit_note,doc.debit_note)==(initial.credit_note,initial.debit_note) if posting
                  else not doc.credit_note and not doc.debit_note)
             and doc.approved_by==checker and doc.approved_at and doc.requested_at,
             "Correction request is not in the required state.")
    require_distinct_billing_review(doc.requested_by,checker)
    _require(doc.name==doc.request_id and doc.owner==doc.requested_by
             and doc.request_digest==_request_digest(doc)
             and get_datetime(doc.approved_at)>=get_datetime(doc.requested_at)
             and doc.approval_digest==_digest(dict(request=doc.name,request_digest=doc.request_digest,
                checker=checker,approved_at=get_datetime(doc.approved_at).isoformat(timespec="microseconds"))),
             "Correction approval fingerprint mismatch.")
    for field,value in (("billing_batch",context["batch"]),("sales_invoice",context["sales_invoice"]),
                        ("purchase_invoice",context["purchase_invoice"]),("issuing_company",context["issuing_company"]),
                        ("requesting_company",context["requesting_company"]),("original_approval_digest",context["approval_digest"])):
        _require(doc.get(field)==value,"Correction approved evidence mismatch: "+field)
    _require(_integer(doc.amount_cents)==context["original_amount_cents"],"Correction amount mismatch.")
    return doc,context


def _check_note(note,original,total,day, *, submitted=False):
    sales=original.doctype=="Sales Invoice"
    party="customer" if sales else "supplier"
    account="debit_to" if sales else "credit_to"
    item_ref="sales_invoice_item" if sales else "purchase_invoice_item"
    item_account="income_account" if sales else "expense_account"
    _require(note.doctype==original.doctype and note.docstatus==(1 if submitted else 0) and note.is_return
             and note.return_against==original.name and note.company==original.company
             and note.get(party)==original.get(party) and note.get(account)==original.get(account)
             and note.currency=="PHP" and _integer(note.conversion_rate,100)==100
             and getdate(note.posting_date)==day and not note.update_stock
             and not note.get("is_paid") and not note.get("taxes") and not note.get("payments")
             and not note.get("advances") and not note.get("taxes_and_charges")
             and not note.get("inter_company_invoice_reference") and not note.get("update_outstanding_for_self"),
             "Correction draft header mismatch.")
    for field in ("net_total","grand_total","base_net_total","base_grand_total"):
        _require(_integer(note.get(field),100)==-total,"Correction draft total mismatch: "+field)
    _require(len(note.items)==len(original.items),"Correction draft row count mismatch.")
    for row,source in zip(note.items,original.items):
        _require(row.get(item_ref)==source.name and row.item_code==source.item_code
                 and row.description==source.description and row.uom==source.uom
                 and row.get(item_account)==source.get(item_account) and row.cost_center==source.cost_center
                 and (sales or row.department==source.department)
                 and _integer(row.qty,1000)==-_integer(source.qty,1000)
                 and _integer(row.rate,100)==_integer(source.rate,100)
                 and _integer(row.net_amount,100)==-_integer(source.net_amount,100)
                 and _integer(row.conversion_factor,100)==_integer(source.conversion_factor,100),
                 "Correction draft source row mismatch.")
    for ledger in (("Stock Ledger Entry",) if submitted else ("GL Entry","Payment Ledger Entry","Stock Ledger Entry")):
        _require(not frappe.db.sql("SELECT name FROM "+chr(96)+"tab"+ledger+chr(96)+
                 " WHERE voucher_type=%s AND voucher_no=%s FOR UPDATE",(note.doctype,note.name)),
                 "Correction draft unexpectedly has ledger evidence.")


def _build_approved_note(original,total,day):
    """Map a locked, fully validated billing original to one native draft.

    This private builder is reachable only after _approved_request has checked
    the original named checker, both Company grants, request fingerprints,
    scopes, source membership and wholly unpaid GL/PLE evidence. It consumes the
    verified document object, not an arbitrary user-supplied DocType or name.
    Use the native field/child mapping primitives, not the ordinary Desk
    make_return_doc entrypoint (which requires broad invoice create/read).
    No permission grant, user switch, global ignore flag or mapper patch.
    Native insert/validation and the protected-object token remain mandatory.
    """
    sales=original.doctype=="Sales Invoice"
    _require(original.doctype in ("Sales Invoice","Purchase Invoice")
             and original.docstatus==1 and not original.is_return and not original.update_stock
             and not original.get("is_pos") and not original.get("is_paid")
             and not original.get("taxes") and not original.get("advances") and not original.get("payments")
             and not original.get("taxes_and_charges") and not flt(original.get("discount_amount"))
             and not flt(original.get("additional_discount_percentage"))
             and _integer(original.grand_total,100)==total
             and _integer(original.outstanding_amount,100)==total,
             "Controlled correction source is outside full unpaid non-stock scope.")
    item_ref="sales_invoice_item" if sales else "purchase_invoice_item"
    dt=original.doctype
    table_maps={dt:{"doctype":dt,"validation":{"docstatus":["=",1]}},
                dt+" Item":{"doctype":dt+" Item"},
                "Payment Schedule":{"doctype":"Payment Schedule"}}
    note=frappe.new_doc(dt)
    note.run_method("before_mapping",original,table_maps)
    map_doc(original,note,table_maps[dt])
    note.set("items",[])
    for source in original.items:
        _require(source.doctype==dt+" Item" and source.parent==original.name
                 and _integer(source.qty,1000)>0 and not source.get("is_free_item")
                 and not any(source.get(k) for k in
                    ("sales_order","delivery_note","purchase_order","purchase_receipt",
                     "so_detail","dn_detail","po_detail","pr_detail","asset",
                     "serial_no","batch_no","serial_and_batch_bundle","rejected_serial_no"))
                 and not flt(source.get("rejected_qty")),
                 "Controlled correction source row is outside non-stock scope.")
        row=map_child_doc(source,note,table_maps[dt+" Item"],original)
        row.qty=-flt(source.qty)
        row.stock_qty=-flt(source.get("stock_qty"))
        row.set(item_ref,source.name)
        row.pricing_rules=None
        if not sales:
            row.received_qty=-flt(source.get("received_qty"))
            row.rejected_qty=0
        for field in ("tax_withholding_category","apply_tds"):
            if row.meta.has_field(field):
                row.set(field,source.get(field))
    note.is_return=1
    note.return_against=original.name
    note.inter_company_invoice_reference=None
    note.update_stock=0
    note.update_outstanding_for_self=0
    note.ignore_pricing_rule=1
    note.set("pricing_rules",[])
    note.set("taxes",[])
    note.set("advances",[])
    note.taxes_and_charges=None
    note.set_warehouse=""
    note.posting_date=day
    note.set_posting_time=1
    note.set("payment_schedule",[])
    if sales:
        note.is_debit_note=0
        note.is_pos=0
        note.consolidated_invoice=""
        note.pos_closing_entry=""
        note.party_account_currency=original.party_account_currency
        note.set("payments",[])
        note.update_billed_amount_in_delivery_note=True
        for source in original.get("payment_schedule") or []:
            term=map_child_doc(source,note,table_maps["Payment Schedule"],original)
            term.payment_amount=-flt(source.payment_amount)
        if not note.select_print_heading:
            note.select_print_heading=frappe.get_cached_value("Print Heading",frappe._("Credit Note"))
    else:
        note.paid_amount=0
        note.base_paid_amount=0
        note.payment_terms_template=""
        note.select_print_heading=frappe.get_cached_value("Print Heading",frappe._("Debit Note"))
    note.tax_withholding_group=original.tax_withholding_group
    note.ignore_tax_withholding_threshold=original.ignore_tax_withholding_threshold
    note.run_method("calculate_taxes_and_totals")
    note.run_method("after_mapping",original)
    note.set_onload("load_after_mapping",True)
    return note


def _insert_note(original,total,day):
    note=_build_approved_note(original,total,day)
    note.flags["_ccpc_correction_draft_token"]=_CORRECTION_DRAFT_TOKEN
    note.flags["_ccpc_correction_original"]=original.name
    try:
        note.insert(ignore_permissions=True)
    finally:
        note.flags.pop("_ccpc_correction_draft_token",None)
        note.flags.pop("_ccpc_correction_original",None)
    note.reload()
    _check_note(note,original,total,day)
    return note.name


def create_correction_drafts(name,posting_date):
    """Save both exact native non-stock return drafts or neither."""
    doc,context=_approved_request(name)
    sales=frappe.get_doc("Sales Invoice",context["sales_invoice"],for_update=True)
    purchase=frappe.get_doc("Purchase Invoice",context["purchase_invoice"],for_update=True)
    _require(bool(posting_date),"Correction posting date is required.")
    day=getdate(posting_date)
    _require(max(getdate(sales.posting_date),getdate(purchase.posting_date))<=day<=getdate(nowdate()),
             "Correction date must not precede the originals or be in the future.")
    total=context["original_amount_cents"]
    savepoint="ccpc_correction_drafts_"+uuid4().hex
    frappe.db.savepoint(savepoint)
    try:
        credit=_insert_note(sales,total,day)
        debit=_insert_note(purchase,total,day)
        frappe.db.set_value(REQUEST,name,dict(status="Drafted",credit_note=credit,debit_note=debit))
        frappe.clear_document_cache(REQUEST,name)
    except Exception:
        frappe.db.rollback(save_point=savepoint)
        frappe.clear_document_cache(REQUEST,name)
        raise
    return dict(credit_note=credit,debit_note=debit)

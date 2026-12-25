"""Locked, read-only billing source evidence. No batch creation or invoice posting.

Initial review scope: one exact-quantity Moving Average PHP issue, no returns,
no equipment/job order, exact posted cost and signed issuer finance evidence.
The caller must keep the transaction through any later claim/posting operation.
"""
from dataclasses import dataclass
from decimal import Decimal

import frappe
from frappe.utils import getdate

from ccpcerp.ccpc_erp.intercompany_billing_authority import PREPARER_ROLE, require_billing_actor
from ccpcerp.ccpc_erp.linked_return_source import _read_original_issue, _integer, _require
from ccpcerp.ccpc_erp.linked_return_prepare import _verify_historical_finance


@dataclass(frozen=True)
class BillingSource:
    slip: str
    voucher: str
    row: str
    issuing_company: str
    requesting_company: str
    requesting_department: str
    issuing_department: str
    item: str
    quantity: int | Decimal
    cost_cents: int
    unit_cost_cents: int
    posting_date: str
    expense_revision: str
    center_revision: str


def read_billing_source(slip_name, voucher, row_name, issuing, requesting, period_start, period_end):
    """Authorize and re-read an unclaimed source for preparation."""
    return _read_billing_source(slip_name, voucher, row_name, issuing, requesting,
                                period_start, period_end)


def _read_billing_source(slip_name, voucher, row_name, issuing, requesting, period_start, period_end,
                         *, claimed_batch=None):
    """Only a checker may revalidate an existing, exactly identified claim."""
    from ccpcerp.ccpc_erp.intercompany_billing_authority import CHECKER_ROLE
    require_billing_actor(CHECKER_ROLE if claimed_batch is not None else PREPARER_ROLE, issuing, requesting)
    source = _read_original_issue(slip_name, voucher, row_name, billing_pair=(issuing, requesting))
    _verify_historical_finance(source)
    slips = frappe.db.sql(
        "SELECT name,department,work_for_department,equipment,job_order FROM `tabWithdrawal Slip` "
        "WHERE name=%s FOR UPDATE", (slip_name,), as_dict=True)
    _require(len(slips)==1 and not slips[0].equipment and not slips[0].job_order
             and slips[0].work_for_department==source.department,
             "Cross-company billing Department or equipment scope mismatch.")
    buyer_department = slips[0].department
    for company, department in sorted(((issuing, source.department), (requesting, buyer_department))):
        companies = frappe.db.sql("SELECT name,default_currency FROM `tabCompany` WHERE name=%s FOR UPDATE",
                                  (company,), as_dict=True)
        _require(len(companies)==1 and companies[0].name==company and companies[0].default_currency=="PHP",
                 "Both billing Companies must use PHP.")
        rows=frappe.db.sql("SELECT name,company,is_group,disabled FROM `tabDepartment` WHERE name=%s FOR UPDATE",
                           (department,), as_dict=True)
        _require(len(rows)==1 and rows[0].name==department and rows[0].company==company
                 and not rows[0].is_group and not rows[0].disabled,
                 "Billing Department ownership or eligibility mismatch.")
    headers=frappe.db.sql("SELECT posting_date FROM `tabStock Entry` WHERE name=%s FOR UPDATE",
                          (voucher,), as_dict=True)
    _require(len(headers)==1 and period_start and period_end, "Billing period is required.")
    posting=getdate(headers[0].posting_date)
    start,end=getdate(period_start),getdate(period_end)
    _require(start<=posting<=end, "Original issue outside billing period.")
    details=frappe.db.sql("SELECT basic_rate,basic_amount,valuation_rate,amount FROM `tabStock Entry Detail` "
                          "WHERE name=%s AND parent=%s FOR UPDATE", (row_name,voucher),as_dict=True)
    _require(len(details)==1, "Original issue detail missing.")
    d=details[0]
    unit=(source.cost_cents*1000)//_integer(source.quantity,1000)
    _require(_integer(d.basic_rate,100)==unit and _integer(d.valuation_rate,100)==unit
             and _integer(d.basic_amount,100)==source.cost_cents and _integer(d.amount,100)==source.cost_cents,
             "Original detail rates or amounts differ from posted ledger cost.")
    returns=frappe.db.sql("SELECT name FROM `tabCCPC Material Return` WHERE original_issue=%s OR withdrawal_slip=%s FOR UPDATE",
                         (voucher,slip_name),as_dict=True)
    reversals=frappe.db.sql("SELECT name FROM `tabCCPC Material Return Reversal` WHERE original_issue=%s OR withdrawal_slip=%s FOR UPDATE",
                           (voucher,slip_name),as_dict=True)
    _require(not returns and not reversals, "Cross-company return history requires separate billing review.")
    claims=frappe.db.sql(
        # Until cancellation/rebilling policy is verified, even cancelled or
        # orphaned claims block reuse. Do not infer that a cancellation is safe.
        "SELECT name,parent,parenttype,parentfield,stock_entry,withdrawal_slip FROM `tabIntercompany Material Billing Item` "
        "WHERE stock_entry_detail=%s ORDER BY name FOR UPDATE",
        (row_name,),as_dict=True)
    if claimed_batch is None:
        _require(not claims, "Original issue row already claimed by a billing batch.")
    else:
        _require(len(claims)==1 and claims[0].parent==claimed_batch
                 and claims[0].parenttype=="Intercompany Material Billing Batch"
                 and claims[0].parentfield=="items" and claims[0].stock_entry==voucher
                 and claims[0].withdrawal_slip==slip_name,
                 "Original issue claim does not belong to the reviewed batch.")
    return BillingSource(slip_name,voucher,row_name,issuing,requesting,buyer_department,
                         source.department,source.item,source.quantity,source.cost_cents,unit,
                         str(posting),source.expense_revision,source.center_revision)

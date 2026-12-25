"""Read-only locked original issue evidence for bounded linked returns.

Internal adapter only: no whitelisted endpoint, no receipt posting, no commits.
Caller owns transaction and must enforce named actor permissions. Future posting
must also lock and reconcile prior return records when using allow_history.
The default first-return path continues to reject any recorded return.
"""
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

import frappe

from ccpcerp.ccpc_erp.linked_return_policy import ReturnPolicyError, allocate_return


@dataclass(frozen=True)
class OriginalIssue:
    slip: str
    voucher: str
    row: str
    company: str
    item: str
    warehouse: str
    department: str
    expense_account: str
    cost_center: str
    equipment: str
    equipment_code: str
    item_group: str
    expense_revision: str
    center_revision: str
    quantity: int | Decimal
    cost_cents: int


def _require(condition, message):
    if not condition:
        raise ReturnPolicyError(message)


def _integer(value, multiplier=1):
    try:
        result = Decimal(str(value)) * multiplier
        if not result.is_finite() or result != result.to_integral_value():
            raise ReturnPolicyError("Nonintegral source quantity or cent amount.")
        return int(result)
    except (InvalidOperation, ValueError, TypeError) as exc:
        raise ReturnPolicyError("Invalid source quantity or cost.") from exc


def _billing_quantity(value):
    """Exact signed thousandth-unit quantity, used only by billing callers."""
    try:
        return Decimal(_integer(value,1000))/1000
    except ReturnPolicyError as exc:
        raise ReturnPolicyError("Billing quantity must be exact to three decimal places.") from exc


def _billing_quantity_token(value):
    """Preserve legacy whole-unit approval JSON; canonicalize fractions."""
    qty=_billing_quantity(value)
    return int(qty) if qty==qty.to_integral_value() else format(qty.normalize(),"f")


def read_original_issue(slip_name, voucher, row_name, *, allow_history=False):
    """Same-company return contract remains unchanged."""
    return _read_original_issue(slip_name, voucher, row_name, allow_history=allow_history)


def _read_original_issue(slip_name, voucher, row_name, *, allow_history=False, billing_pair=None):
    """Internal ledger evidence reader; billing must independently authorize its pair."""

    slips = frappe.db.sql(
        "SELECT name,company,requesting_company,status,source_warehouse FROM `tabWithdrawal Slip` "
        "WHERE name=%s FOR UPDATE", (slip_name,), as_dict=True)
    _require(len(slips) == 1, "Original Withdrawal Slip missing.")
    slip = slips[0]
    if billing_pair is None:
        _require(slip.company == slip.requesting_company and slip.status in
                 ("Fully Issued", "Issued with Shortage"), "Original same-company issued slip required.")
    else:
        _require(billing_pair == (slip.company, slip.requesting_company)
                 and slip.company != slip.requesting_company and slip.status in
                 ("Fully Issued", "Issued with Shortage"), "Original cross-company issued slip required.")
    entries = frappe.db.sql(
        "SELECT name,company,docstatus,purpose,withdrawal_slip,department FROM `tabStock Entry` "
        "WHERE withdrawal_slip=%s AND docstatus=1 FOR UPDATE",
        (slip_name,), as_dict=True)
    _require(len(entries) == 1 and entries[0].name == voucher,
             "Exactly one active original issue required.")
    entry = entries[0]
    _require(entry.purpose == "Material Issue" and entry.company == slip.company,
             "Original Material Issue Company or purpose mismatch.")
    rows = frappe.db.sql(
        "SELECT name,item_code,s_warehouse,t_warehouse,transfer_qty,withdrawal_slip_item,stock_uom,"
        "department,expense_account,cost_center,ccpc_equipment_at_issue,ccpc_equipment_code_at_issue,"
        "ccpc_item_group_at_issue,ccpc_expense_mapping_revision,ccpc_center_mapping_revision,"
        "ccpc_center_assignment_source FROM `tabStock Entry Detail` "
        "WHERE parent=%s AND parenttype='Stock Entry' FOR UPDATE",
        (voucher,), as_dict=True)
    _require(len(rows) == 1 and rows[0].name == row_name,
             "Single original issue row required.")
    row = rows[0]
    _require(row.s_warehouse == slip.source_warehouse and not row.t_warehouse
             and row.department and row.department == entry.department,
             "Original warehouse or Department mismatch.")
    children = frappe.db.sql(
        "SELECT item_code,issued_qty,returned_qty,net_used_qty FROM `tabWithdrawal Slip Item` "
        "WHERE name=%s AND parent=%s FOR UPDATE",
        (row.withdrawal_slip_item,slip_name), as_dict=True)
    _require(len(children) == 1 and children[0].item_code == row.item_code,
             "Original Withdrawal item mismatch.")
    child = children[0]
    quantity = _integer if billing_pair is None else _billing_quantity
    qty = quantity(row.transfer_qty)
    returned = quantity(child.returned_qty)
    _require(qty > 0 and quantity(child.issued_qty) == qty and
             0 <= returned <= qty and quantity(child.net_used_qty) == qty-returned,
             "Original issue tracking mismatch.")
    _require(allow_history or returned == 0,
             "Only original issue without recorded returns is supported.")
    item = frappe.db.get_value("Item",row.item_code,
                               ["is_stock_item","has_serial_no","has_batch_no","valuation_method","stock_uom"],as_dict=True)
    _require(item and item.is_stock_item and not item.has_serial_no and not item.has_batch_no
             and item.valuation_method == "Moving Average", "Plain Moving Average stock item required.")
    if billing_pair is not None:
        _require(row.stock_uom and row.stock_uom==item.stock_uom,
                 "Original material stock UOM mismatch.")
        uom=frappe.db.sql("SELECT must_be_whole_number FROM `tabUOM` WHERE name=%s FOR UPDATE",
                          (row.stock_uom,),as_dict=True)
        _require(len(uom)==1,"Original material UOM missing.")
        _require(not uom[0].must_be_whole_number or qty==qty.to_integral_value(),
                 "Fractional billing quantity is not permitted by the source UOM.")
    _require(frappe.db.get_value("Company",entry.company,"default_currency") == "PHP",
             "Only PHP company accounting is supported.")
    sle = frappe.db.sql(
        "SELECT item_code,warehouse,actual_qty,stock_value_difference,company FROM `tabStock Ledger Entry` "
        "WHERE voucher_type='Stock Entry' AND voucher_no=%s AND voucher_detail_no=%s AND is_cancelled=0 FOR UPDATE",
        (voucher,row_name), as_dict=True)
    _require(len(sle)==1 and sle[0].item_code==row.item_code and sle[0].warehouse==row.s_warehouse
             and sle[0].company==entry.company and -quantity(sle[0].actual_qty)==qty,
             "Original active Stock Ledger evidence mismatch.")
    cents = -_integer(sle[0].stock_value_difference,100)
    _require(all((row.expense_account,row.cost_center,row.ccpc_item_group_at_issue,
                  row.ccpc_expense_mapping_revision,row.ccpc_center_mapping_revision))
             and row.ccpc_center_assignment_source=="Signed Department Revision",
             "Original signed mapping references required.")
    _require((row.ccpc_equipment_at_issue or "") == (row.ccpc_equipment_code_at_issue or ""),
             "Original equipment snapshot mismatch.")
    gl = frappe.db.sql(
        "SELECT account,company,department,cost_center,debit,credit FROM `tabGL Entry` "
        "WHERE voucher_type='Stock Entry' AND voucher_no=%s AND is_cancelled=0 FOR UPDATE",
        (voucher,), as_dict=True)
    _require(gl and all(g.company==entry.company for g in gl), "Original GL Company mismatch.")
    _require(sum(_integer(g.debit,100) for g in gl)==cents and
             sum(_integer(g.credit,100) for g in gl)==cents,"Original GL totals mismatch.")
    expenses=[g for g in gl if g.account==row.expense_account]
    _require(expenses and all(g.department==row.department and g.cost_center==row.cost_center for g in expenses)
             and sum(_integer(g.debit,100)-_integer(g.credit,100) for g in expenses)==cents,
             "Original mapped Department expense mismatch.")
    if billing_pair is None:
        allocate_return(issued_qty=qty,issue_cost_cents=cents,returned_qty=0,
                        returned_cost_cents=0,requested_qty=1)
    else:
        _require(cents>0,"Original issue quantity and cost must be positive.")
        # Billing requires a cent-exact unit rate, without invoking the whole-unit
        # physical return allocator. Integer arithmetic avoids rounding.
        milli=_integer(qty,1000)
        _require((cents*1000)%milli==0,"Original cost per stock unit must be exact in cents.")
    return OriginalIssue(slip_name,voucher,row_name,entry.company,row.item_code,row.s_warehouse,
                         row.department,row.expense_account,row.cost_center,row.ccpc_equipment_at_issue or "",
                         row.ccpc_equipment_code_at_issue or "",row.ccpc_item_group_at_issue,
                         row.ccpc_expense_mapping_revision,row.ccpc_center_mapping_revision,qty,cents)

"""Pure, fail-closed quantity/cost policy for a future linked return service.

Not a posting API. The eventual adapter must lock and validate the original
submitted issue, its active SLE and GL, and prior submitted returns before
calling this policy. Initial scope: whole stock units and exact PHP cent
cost per unit; no serial/batch, cross-company, or fractional-cost returns.
"""
from dataclasses import dataclass


class ReturnPolicyError(ValueError):
    pass


@dataclass(frozen=True)
class ReturnAllocation:
    quantity: int
    value_cents: int
    cumulative_quantity: int
    cumulative_value_cents: int
    remaining_quantity: int


def allocate_return(*, issued_qty, issue_cost_cents, returned_qty,
                    returned_cost_cents, requested_qty):
    """Allocate at original posted cost; reject inconsistent prior evidence."""
    values = (issued_qty, issue_cost_cents, returned_qty,
              returned_cost_cents, requested_qty)
    if any(type(value) is not int for value in values):
        raise ReturnPolicyError("Whole units and integer cent amounts are required.")
    if issued_qty <= 0 or issue_cost_cents <= 0:
        raise ReturnPolicyError("Original issue quantity and cost must be positive.")
    if issue_cost_cents % issued_qty:
        raise ReturnPolicyError("Original cost per stock unit must be exact in cents.")
    unit_cost = issue_cost_cents // issued_qty
    if not 0 <= returned_qty <= issued_qty or returned_cost_cents != returned_qty * unit_cost:
        raise ReturnPolicyError("Prior return quantity and cost evidence is inconsistent.")
    if requested_qty <= 0 or requested_qty > issued_qty - returned_qty:
        raise ReturnPolicyError("Return quantity must be positive and within the unreturned issue quantity.")
    total = returned_qty + requested_qty
    return ReturnAllocation(requested_qty, requested_qty * unit_cost,
                            total, total * unit_cost, issued_qty - total)

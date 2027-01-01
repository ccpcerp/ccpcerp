"""Operational identification of physical units without financial valuation."""
from ccpcerp.ccpc_erp.pm_state import text, optional_text

REQUIRED = {"asset_id", "company", "equipment_type"}
OPTIONAL = {"manufacturer", "model", "serial_number", "specifications", "native_asset"}
IDENTITY_FIELDS = ("asset_id", "company", "equipment_type", "native_asset")


def identity(values):
    """Validate operational master input; missing historical values stay absent."""
    if type(values) is not dict or not REQUIRED <= values.keys() or values.keys() - REQUIRED - OPTIONAL:
        raise ValueError("Invalid operational asset fields")
    result = {k: text(values[k], k) for k in REQUIRED}
    for k in OPTIONAL:
        result[k] = optional_text(values.get(k), k, 2000 if k == "specifications" else 140) or None
    return result


def check_native_reference(unit, reference):
    """Optional accounting reference must be real, submitted and same-company.

    Caller obtains the reference from the actual database. No financial value is
    required or copied; this helper does not authorize any Asset operation.
    """
    if not unit.get("native_asset"):
        if reference is not None:
            raise ValueError("Unexpected native Asset reference")
        return
    if (reference is None or reference.get("name") != unit["native_asset"]
            or reference.get("company") != unit["company"]
            or reference.get("docstatus") != 1
            or reference.get("status") in ("Sold", "Scrapped", "Capitalized")):
        raise ValueError("Invalid optional native Asset reference")

"""HTML print layout for an already authorized PM worklist.

No database calls, external assets, inline scripts or writes. This is not
an authorization boundary: callers must obtain the worklist server-side.
"""
from html import escape
from decimal import Decimal, InvalidOperation

from ccpcerp.ccpc_erp.pm_recurrence import CATEGORIES


def _e(value):
    return escape("" if value is None else str(value), quote=True)


def _group_equipment(report):
    """One row per equipment, retaining all due schedule references."""
    grouped = {}
    for row in report["rows"]:
        if row["category"] != report["category"]:
            raise ValueError("Mixed worklist category")
        key = row["equipment_number"]
        group = grouped.setdefault(key, [])
        if group and any(group[0][field] != row[field] for field in (
                "equipment_description", "section", "physical_location")):
            raise ValueError("Inconsistent equipment report identity")
        if any(r["maintenance_point"] == row["maintenance_point"] for r in group):
            raise ValueError("Duplicate lubrication task in equipment report")
        group.append(row)
    return list(grouped.values())


def _lubricant(row):
    return " / ".join(_e(x) for x in
                      (row["lubricant"], row["lubricant_specification"]) if x)


def _quantity(row):
    if row["planned_quantity"] is None or not row["quantity_uom"]:
        return None
    try:
        amount = Decimal(str(row["planned_quantity"]))
    except InvalidOperation as exc:
        raise ValueError("Invalid required quantity") from exc
    if not amount.is_finite() or amount <= 0:
        return None
    return amount


def _amount(value):
    return format(value.normalize(), "f")


def _required_quantities(group):
    # A single approved group quantity is already a total; never multiply
    # by a point count or convert between units or lubricant specifications.
    if len(group) == 1:
        row = group[0]
        amount = _quantity(row)
        qty = ("<strong>Quantity not configured — confirm before servicing</strong>"
               if amount is None else "<strong>"+_e(_amount(amount))+" "
               +_e(row["quantity_uom"])+"</strong>")
        return _lubricant(row)+"<br>"+qty
    totals = {}
    missing = []
    detail = []
    for i, row in enumerate(group, 1):
        amount = _quantity(row)
        if amount is None:
            missing.append(str(i))
            continue
        key = (row["lubricant"], row["lubricant_specification"], row["quantity_uom"])
        totals[key] = totals.get(key, Decimal(0)) + amount
        detail.append(str(i)+": "+_lubricant(row)+" "+_e(_amount(amount))+" "+_e(row["quantity_uom"]))
    lines = []
    for (item, spec, unit), total in totals.items():
        label = " / ".join(_e(v) for v in (item, spec) if v)
        lines.append(label+"<br><strong>"+("Known subtotal: " if missing else "Required total: ")
                     +_e(_amount(total))+" "+_e(unit)+"</strong>")
    if missing:
        lines.append("<strong>Quantity not configured — confirm before servicing (task "
                     +_e(", ".join(missing))+")</strong>")
    if detail:
        lines.append("<small>"+"<br>".join(detail)+"</small>")
    return "<br>".join(lines)


def _by_task(group, field, overdue=False):
    values = [(_e(row[field]) or "—") + (" (Overdue)" if overdue and row["overdue"] else "")
              for row in group]
    if all(v == values[0] for v in values):
        return values[0]
    return "<br>".join(str(i)+": "+v for i, v in enumerate(values, 1))


def render_worklist(report):
    if report["category"] not in CATEGORIES:
        raise ValueError("Unknown lubrication activity")
    title = "DUE FOR " + report["category"].upper()
    headings = ("Equipment / description", "Section / location", "Due points / groups",
                "Lubricant / required qty", "Last completed", "Due date",
                "Actual completion date", "Actual qty / UOM", "Remarks")
    header = "".join("<th>"+_e(h)+"</th>" for h in headings)
    lines = []
    groups = _group_equipment(report)
    for group in groups:
        row = group[0]
        tasks = "<br>".join(
            (str(i)+". " if len(group)>1 else "")+_e(task["maintenance_point"])
            +"<small> — Cycle "+_e(task["sequence"])+" / Rev "+_e(task["revision"])+"</small>"
            for i, task in enumerate(group, 1))
        cells = (
            _e(row["equipment_number"])+"<br>"+_e(row["equipment_description"]),
            _e(row["section"])+"<br>"+_e(row["physical_location"]),
            tasks, _required_quantities(group),
            _by_task(group, "last_completion"), _by_task(group, "due", overdue=True),
            "", "", "",
        )
        lines.append("<tr>"+"".join("<td>"+v+"</td>" for v in cells)+"</tr>")
    if not lines:
        lines.append('<tr><td colspan="9">No outstanding activities in the selected scope.</td></tr>')
    info = ("Company: "+_e(report["company"])+" | Department: "+_e(report["department"])
            +" | Section: "+_e(report["section"] or "All")
            +" | Through: "+_e(report["through"])+" | Generated: "+_e(report["printed_at"]))
    range_info = ("From: "+_e(report["start"] or "Not limited")
                  +" | Include earlier overdue: "+("Yes" if report["include_overdue"] else "No"))
    notice = ("Unavailable schedules excluded: "+_e(report["unavailable_count"])
              +". Resolve these with authorized maintenance staff before servicing.")
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'><title>"+_e(title)
        +"</title><style>"
        "@page{size:A4 landscape;margin:10mm}body{font:10pt Arial,sans-serif;color:#111}"
        "h1{font-size:16pt;margin:0 0 5mm}p{margin:2mm 0}"
        "table{width:100%;border-collapse:collapse;table-layout:fixed}"
        "th,td{border:1px solid #333;padding:2mm;text-align:left;vertical-align:top;overflow-wrap:anywhere}"
        "thead{display:table-header-group}tr{break-inside:avoid;page-break-inside:avoid}"
        "td{height:9mm}th:nth-child(1){width:17%}th:nth-child(4){width:16%}"
        ".sign{display:flex;justify-content:space-between;margin-top:12mm;break-inside:avoid}"
        ".sign div{width:42%;border-top:1px solid;padding-top:2mm}"
        "</style></head><body><h1>"+_e(title)+"</h1><p>"+info+"</p><p>"+range_info
        +"</p><p>Outstanding activities: "+_e(len(report["rows"]))+"</p>"
        +"<p>Equipment: "+_e(len(groups))+"</p>"
        +"<table><thead><tr>"+header+"</tr></thead><tbody>"+"".join(lines)
        +"</tbody></table><p>"+notice+"</p><p>Record actual completion dates only for work performed. "
        "One row per equipment. If only some listed tasks are finished, note the completed task numbers and actual dates; do not mark the whole row complete. "
        "Follow approved maintenance and plant safety procedures.</p>"
        "<div class='sign'><div>Lubricator / Date</div><div>Supervisor / Date</div></div></body></html>")

"""HTML print layout for an already authorized PM worklist.

No database calls, external assets, inline scripts or writes. This is not
an authorization boundary: callers must obtain the worklist server-side.
"""
from html import escape

from ccpcerp.ccpc_erp.pm_recurrence import CATEGORIES


def _e(value):
    return escape("" if value is None else str(value), quote=True)


def render_worklist(report):
    if report["category"] not in CATEGORIES:
        raise ValueError("Unknown lubrication activity")
    title = "DUE FOR " + report["category"].upper()
    headings = ("Equipment / description", "Section / location", "Lubrication point",
                "Lubricant / required qty", "Last completed", "Due date",
                "Actual completion date", "Actual qty / UOM", "Remarks")
    header = "".join("<th>"+_e(h)+"</th>" for h in headings)
    lines = []
    for row in report["rows"]:
        if row["category"] != report["category"]:
            raise ValueError("Mixed worklist category")
        qty = ("<strong>Quantity not configured — confirm before servicing</strong>"
               if row["planned_quantity"] is None or not row["quantity_uom"]
               else "<strong>"+_e(row["planned_quantity"])+" "+_e(row["quantity_uom"])+"</strong>")
        lubricant = " / ".join(_e(x) for x in
            (row["lubricant"], row["lubricant_specification"]) if x)
        due = _e(row["due"]) + (" (Overdue)" if row["overdue"] else "")
        cells = (
            _e(row["equipment_number"])+"<br>"+_e(row["equipment_description"]),
            _e(row["section"])+"<br>"+_e(row["physical_location"]),
            _e(row["maintenance_point"])+"<br>Cycle "+_e(row["sequence"])+" / Rev "+_e(row["revision"]),
            lubricant+"<br>"+qty,
            _e(row["last_completion"]), due, "", "", "",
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
        +"<table><thead><tr>"+header+"</tr></thead><tbody>"+"".join(lines)
        +"</tbody></table><p>"+notice+"</p><p>Record actual completion dates only for work performed. "
        "Follow approved maintenance and plant safety procedures.</p>"
        "<div class='sign'><div>Lubricator / Date</div><div>Supervisor / Date</div></div></body></html>")

"""Print approved physical-location-based aircon cleaning worklists.

Pure renderer, not a permission boundary. The caller supplies an independently
authorized inventory; due_groups checks company and location scope consistency.
"""
from html import escape

from ccpcerp.ccpc_erp.aircon_asset_state import due_groups
from ccpcerp.ccpc_erp.pm_state import day


def _e(value):
    return escape("" if value is None else str(value), quote=True)


def render_worklist(rows, *, company, through, locations, printed_at, room=None):
    groups = due_groups(rows, company=company, through=through,
                        locations=locations, room=room)
    headers = ("Aircon unit / installation", "Office / room", "Cleaning frequency", "Last cleaned",
               "Due date", "Actual cleaning date", "Remarks")
    sections = []
    total = 0
    for physical_location, units in groups:
        body = []
        for unit in units:
            total += 1
            cells = (
                _e(unit["operational_asset"])+"<br>"+_e(unit["equipment"])+" — "+_e(unit.get("equipment_description"))
                +"<br>"+_e(unit.get("component_position"))+"<br><small>Assignment: "+_e(unit["equipment_asset_assignment"])
                +" | Cycle: "+_e(unit["occurrence_sequence"])+" | Rev: "+_e(unit["revision"])+"</small>",
                _e(unit.get("room")),
                _e(unit["interval_count"])+" "+_e(unit["interval_unit"]),
                _e(day(unit["last_completion"]).isoformat()) if unit.get("last_completion") else "",
                _e(day(unit["next_due"]).isoformat()), "", "",
            )
            body.append("<tr>"+"".join("<td>"+cell+"</td>" for cell in cells)+"</tr>")
        # Each physical location has its own verification space: one area in-charge
        # need not certify work in another physical location.
        sections.append("<section><h2>"+_e(physical_location)+"</h2><table><thead><tr>"
                        +"".join("<th>"+_e(h)+"</th>" for h in headers)
                        +"</tr></thead><tbody>"+"".join(body)
                        +"</tbody></table><div class='sign'>"
                        "<div><strong>Performed by:</strong><br><br>"
                        "<span>Aircon Maintenance Personnel / Date</span></div>"
                        "<div><strong>Verified by:</strong><br><br>"
                        "<span>Area In-Charge / Date</span></div></div></section>")
    if not sections:
        sections.append("<p>No outstanding aircon cleaning activities.</p>")
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
            "<title>Due for Aircon Cleaning</title><style>"
            "@page{size:A4 landscape;margin:10mm}body{font:10pt Arial,sans-serif;color:#111}"
            "h1{font-size:16pt}h2{font-size:12pt;break-after:avoid}"
            "table{width:100%;border-collapse:collapse;table-layout:fixed}"
            "th,td{border:1px solid #333;padding:2mm;text-align:left;vertical-align:top;overflow-wrap:anywhere}"
            "thead{display:table-header-group}tr{break-inside:avoid;page-break-inside:avoid}"
            "td{height:9mm}.sign{display:flex;justify-content:space-between;break-inside:avoid;margin:8mm 0}"
            ".sign div{width:43%}.sign span{display:block;border-top:1px solid;padding-top:2mm}"
            "section+section{break-before:page}</style></head><body>"
            "<h1>DUE FOR AIRCON CLEANING</h1><p>Company: "+_e(company)
            +" | Due through: "+_e(day(through).isoformat())+" | Generated: "+_e(printed_at)
            +"</p><p>Selected physical locations: "+_e(", ".join(locations))
            +" | Office / room: "+_e(room or "All")+"</p><p>Outstanding aircon units: "+str(total)
            +"</p>"+"".join(sections)
            +"<p>Record actual cleaning dates only for completed work. Follow approved maintenance and plant safety procedures.</p></body></html>")

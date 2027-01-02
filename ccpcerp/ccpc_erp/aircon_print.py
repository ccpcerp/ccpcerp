"""Equipment Servicing Checklist adapted from the supplied CCPC EMD F004 sample.

Pure renderer, not an authorization boundary. The caller supplies independently
authorized current unit rows. Reference document metadata is not release approval.
"""
from html import escape

from ccpcerp.ccpc_erp.aircon_asset_state import due_groups
from ccpcerp.ccpc_erp.pm_state import day

ACCEPTANCE_ITEMS = (
    "Task Completed.",
    "All machine parts were re-installed and equipment's were left clean.",
    "All Tools and replaced parts are taken away from the area.",
)
HEADERS = ("Item No.", "Equipment No.", "Description", "Frequency", "Location",
           "Due Date", "Date Performed", "Remarks")


def _e(value):
    return escape("" if value is None else str(value), quote=True)


def _date(value):
    value = day(value)
    months = ("Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec")
    return f"{value.day:02d} {months[value.month-1]} {value.year}"


def _frequency(unit):
    count=unit["interval_count"]
    label=unit["interval_unit"]
    if count==1 and label in ("Days","Weeks","Months","Years"):
        label=label[:-1]
    return "Every "+_e(count)+" "+_e(label)


def _acceptance():
    rows="".join("<tr><td>"+str(i)+"</td><td>"+_e(item)+"</td>"
                 "<td class='check'></td><td class='check'></td></tr>"
                 for i,item in enumerate(ACCEPTANCE_ITEMS,1))
    return ("<div class='acceptance'><div class='signature'><strong>Conducted by:</strong>"
            "<div class='line'></div><span>Maintenance Technician</span></div>"
            "<table class='checks'><thead><tr><th>NO</th><th>J.O. ACCEPTANCE CHECKLIST</th>"
            "<th>YES</th><th>NO</th></tr></thead><tbody>"+rows+"</tbody></table>"
            "<div class='signature'><strong>Verified by:</strong><div class='line'></div>"
            "<span>Area Incharge</span></div></div>")


def render_worklist(rows, *, company, through, locations, printed_at, room=None):
    groups = due_groups(rows, company=company, through=through,
                        locations=locations, room=room)
    sections=[]
    total=0
    for physical_location, units in groups:
        body=[]
        for index,unit in enumerate(units,1):
            total+=1
            evidence=("<small>Unit: "+_e(unit["operational_asset"])
                +"<br>Assignment: "+_e(unit["equipment_asset_assignment"])
                +"<br>Cycle: "+_e(unit["occurrence_sequence"])+" | Rev: "+_e(unit["revision"])+"</small>")
            cells=(str(index),_e(unit["equipment"]),_e(unit.get("equipment_description"))
                +"<br>"+evidence,_frequency(unit),_e(unit.get("room") or unit["physical_location"]),
                _date(unit["next_due"]),"","")
            body.append("<tr>"+"".join("<td>"+cell+"</td>" for cell in cells)+"</tr>")
        sections.append("<section><h2>"+_e(physical_location)+"</h2>"
            "<table class='work'><colgroup>"+ "".join("<col style='width:"+w+"%'>" for w in
                ("4","10","24","12","15","11","12","12"))+"</colgroup><thead><tr>"
            +"".join("<th>"+_e(h)+"</th>" for h in HEADERS)
            +"</tr></thead><tbody>"+"".join(body)+"</tbody></table>"+_acceptance()+"</section>")
    if not sections:
        sections.append("<p>No outstanding aircon cleaning activities.</p>")
    return ("<!doctype html><html lang='en'><head><meta charset='utf-8'>"
        "<title>Equipment Servicing Checklist</title><style>"
        "@page{size:A4 landscape;margin:10mm}body{font:10pt Arial,sans-serif;color:#111}"
        ".header{display:grid;grid-template-columns:1fr 1.2fr 1fr;gap:4mm;align-items:start}"
        "h1{font-size:15pt;text-align:center;margin:0}h2{font-size:12pt;text-align:center;margin:3mm 0;break-after:avoid}"
        ".docref{border:1px solid #555;padding:2mm;font-size:8pt}.review{font-size:8pt;color:#555}"
        "table{width:100%;border-collapse:collapse;table-layout:fixed}"
        "th,td{border:1px solid #555;padding:1.6mm;text-align:left;vertical-align:top;overflow-wrap:anywhere}"
        "th{font-weight:normal;text-align:center}thead{display:table-header-group}"
        ".work td{height:10mm}.work tr:nth-child(even){background:#eee}"
        "tr{break-inside:avoid;page-break-inside:avoid}small{font-size:7pt;color:#444}"
        ".acceptance{display:grid;grid-template-columns:1fr 2.5fr 1fr;gap:3mm;align-items:center;"
        "break-inside:avoid;page-break-inside:avoid;margin:3mm 0}"
        ".checks{font-size:8pt}.checks th:first-child,.checks td:first-child{width:7%}"
        ".checks th:nth-child(3),.checks th:nth-child(4){width:7%}"
        ".checks td{padding:1mm}.signature{font-size:9pt}.signature span{display:block;text-align:center}"
        ".line{border-bottom:1px solid #111;margin:4mm 0 1mm}.signature strong{font-weight:normal}"
        "section+section{break-before:page}</style></head><body>"
        "<div class='header'><div><strong>"+_e(company)+"</strong></div>"
        "<h1>EQUIPMENT SERVICING CHECKLIST</h1>"
        "<div class='docref'>Reference: CCPC EMD F004<br>Revision No. 02<br>"
        "Effectivity date: 01 April 2022<br><strong>ERPNext review draft</strong></div></div>"
        "<p><strong>Task: Air Conditioning Unit Servicing</strong></p>"
        "<p class='review'>Due through: "+_e(_date(through))+" | Generated: "+_e(printed_at)
        +" | Selected locations: "+_e(", ".join(locations))
        +" | Office / room: "+_e(room or "All")+" | Outstanding aircon units: "+str(total)
        +"</p>"+"".join(sections)
        +"<p class='review'>Record actual dates only for completed work. Reference metadata identifies the supplied legacy form, not approval of this revised layout.</p></body></html>")

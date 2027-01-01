// Copyright (c) 2026, CCPC and contributors
// For license information, please see license.txt

frappe.ui.form.on("Equipment Registry", {
	setup(frm) {
		frm.set_query("department", () => ({
			filters: { company: frm.doc.company, disabled: 0, is_group: 0 },
		}));
		frm.set_query("section", () => ({
			filters: { company: frm.doc.company, department: frm.doc.department, disabled: 0 },
		}));
	},
	refresh(frm) {
		ccpcRenderEquipmentHistory(frm);
	},
	company(frm) {
		frm.set_value("department", null);
		frm.set_value("section", null);
	},
	department(frm) {
		frm.set_value("section", null);
	},
});


// Separate history views; never load routine PM rows during form refresh.
function ccpcRenderEquipmentHistory(frm) {
    const job=frm.fields_dict.job_order_history_view?.$wrapper;
    const root=frm.fields_dict.lubrication_history_view?.$wrapper;
    if(!job||!root)return;
    const epoch=(frm._ccpc_history_epoch||0)+1;
    frm._ccpc_history_epoch=epoch;
    job.empty();root.empty();
    if(frm.is_new())return;
    const name=frm.doc.name, company=frm.doc.company, department=frm.doc.department;
    const live=()=>frm._ccpc_history_epoch===epoch && frm.doc.name===name
        && frm.doc.company===company && frm.doc.department===department && !frm.is_dirty();
    $("<p class='text-muted'></p>").text(__("Open the equipment's Job Orders using your existing Job Order permissions.")).appendTo(job);
    $("<button type='button' class='btn btn-default btn-sm'></button>").text(__("View Job Orders")).appendTo(job)
        .on("click",()=>{if(live())frappe.set_route("List","Job Order",{equipment:name,company});});
    if(!frappe.user_roles.some(r=>["Maintenance Supervisor","Lubrication Personnel"].includes(r))) {
        $("<p class='text-muted'></p>").text(__("Lubrication history requires authorized maintenance access.")).appendTo(root);
        return;
    }
    const controls=$("<div class='d-flex flex-wrap mb-2'></div>").appendTo(root);
    const category=$("<select class='form-control mr-2 mb-2' style='width:auto'></select>")
        .attr("aria-label",__("Lubrication category")).appendTo(controls);
    ["","Greasing","Change Oil","Motor Greasing"].forEach(x=>$("<option></option>").val(x).text(x||__("All lubrication")).appendTo(category));
    const start=$("<input type='date' class='form-control mr-2 mb-2' style='width:auto'>").attr("aria-label",__("Completed from")).appendTo(controls);
    const through=$("<input type='date' class='form-control mr-2 mb-2' style='width:auto'>").attr("aria-label",__("Completed through")).appendTo(controls);
    const load=$("<button type='button' class='btn btn-primary btn-sm mb-2'></button>").text(__("Load Lubrication History")).appendTo(controls);
    const message=$("<p></p>").attr("aria-live","polite").text(__("History is loaded on request.")).appendTo(root);
    const summary=$("<div></div>").appendTo(root), history=$("<div></div>").appendTo(root);
    const next=$("<button type='button' class='btn btn-default btn-sm'></button>").text(__("Next page")).hide().appendTo(root);
    let cursor=null,busy=false,generation=0;
    const clear=()=>{generation++;cursor=null;summary.empty();history.empty();next.hide();};
    category.add(start).add(through).on("input change",()=>{clear();message.text(__("Load history for the selected filters."));});
    const table=(parent, headings, rows)=>{
        const t=$("<table class='table table-bordered table-sm'></table>").appendTo($("<div class='table-responsive'></div>").appendTo(parent));
        const h=$("<tr></tr>").appendTo($("<thead></thead>").appendTo(t));
        headings.forEach(x=>$("<th scope='col'></th>").text(__(x)).appendTo(h));
        const b=$("<tbody></tbody>").appendTo(t);
        rows.forEach(row=>{const tr=$("<tr></tr>").appendTo(b);row.forEach(v=>$("<td></td>").text(v??"—").appendTo(tr));});
    };
    const fetch=async(more)=>{
        if(busy||!live())return;
        if(!more)clear();
        if(more&&!cursor)return;
        if(start.val()&&through.val()&&start.val()>through.val()){
            message.text(__("Start date must not be after the end date."));return;
        }
        const token=++generation;
        busy=true;controls.find("input,select,button").prop("disabled",true);next.prop("disabled",true);
        try{
            const reply=(await frappe.call({method:"ccpcerp.ccpc_erp.pm_api.get_equipment_history",type:"POST",args:{
                equipment:name,company,department,category:category.val()||null,
                start:start.val()||null,through:through.val()||null,...(more?cursor:{})
            },freeze:true})).message;
            if(!live()||token!==generation){clear();return;}
            if(!reply||reply.equipment!==name||reply.company!==company||reply.department!==department
                ||!Array.isArray(reply.rows)||!Array.isArray(reply.schedules))throw Error("Invalid history response");
            summary.empty();history.empty();
            $("<h6></h6>").text(__("Current lubrication schedules")).appendTo(summary);
            table(summary,["Activity","Lubrication point","Frequency","Last completion","Next due","Status"],
                reply.schedules.map(r=>[r.category,r.maintenance_point,r.interval_count+" "+r.interval_unit,
                    r.last_completion,r.next_due,r.current_section_matches?r.status:__("Section changed — review")]));
            $("<h6></h6>").text(__("Completed lubrication activities")).appendTo(history);
            if(!reply.rows.length)$("<p class='text-muted'></p>").text(__("No matching history records.")).appendTo(history);
            else table(history,["Actual completion","Activity","Point","Original due","Next due at completion","Lubricant","Actual quantity","Performed by","Remarks"],
                reply.rows.map(r=>[r.completed_on,r.category,r.maintenance_point,r.original_due,r.next_due_at_completion,
                    [r.lubricant,r.lubricant_specification].filter(Boolean).join(" / "),
                    r.actual_quantity==null?null:r.actual_quantity+" "+(r.actual_quantity_uom||""),
                    r.performed_by,r.remarks]));
            cursor=reply.next_cursor||null;
            next.toggle(Boolean(cursor));
            message.text(__("Read-only history for this equipment and authorized department."));
        }catch(_){clear();message.text(__("Unable to load authorized lubrication history."));}
        finally{busy=false;controls.find("input,select,button").prop("disabled",false);next.prop("disabled",false);}
    };
    load.on("click",()=>fetch(false));next.on("click",()=>fetch(true));
}

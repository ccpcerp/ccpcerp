/* Routine PM: explicit selection, individual dates, no electronic approval. */
const PM_API = "ccpcerp.ccpc_erp.pm_api.";
const PM_CATEGORIES = ["Greasing", "Change Oil", "Motor Greasing"];

function ccpcPMGroups(rows) {
    const groups=new Map(), seen=new Set();
    for(const row of rows){
        if(!row.equipment_number||!row.schedule||seen.has(row.schedule))
            throw Error("Invalid or duplicate worklist activity.");
        seen.add(row.schedule);
        if(!groups.has(row.equipment_number))groups.set(row.equipment_number,[]);
        const group=groups.get(row.equipment_number);
        if(group.length&&(group[0].equipment_description!==row.equipment_description||
            group[0].category!==row.category||group[0].section!==row.section))
            throw Error("Inconsistent equipment group.");
        group.push(row);
    }
    return [...groups.values()];
}

function ccpcPMSetGroup(group,entries,selected,date) {
    for(const row of group){
        if(!entries.has(row.schedule))throw Error("Unknown worklist activity.");
    }
    for(const row of group){
        const entry=entries.get(row.schedule);
        entry.selected=selected;
        if(selected&&date)entry.date=date;
    }
}

function ccpcPMGroupState(group,entries) {
    const selected=group.filter(r=>entries.get(r.schedule)?.selected).length;
    return {selected,all:selected===group.length,partial:selected>0&&selected<group.length};
}

function ccpcPMSelected(rows, entries, today) {
    const result = [];
    for (const row of rows) {
        const entry = entries.get(row.schedule);
        if (!entry?.selected) continue;
        if (!/^\d{4}-\d{2}-\d{2}$/.test(entry.date) || entry.date > today)
            throw Error("Enter a valid actual completion date for every selected activity.");
        const payload={schedule:row.schedule, sequence:row.sequence, revision:row.revision,
            due:row.due, completed_on:entry.date};
        if(entry.remarks)payload.remarks=entry.remarks.trim();
        result.push(payload);
    }
    if (!result.length || result.length > 200)
        throw Error("Select 1 to 200 completed activities.");
    return result;
}

function ccpcPMCanSave(roles) {
    return roles.includes("Lubrication Personnel") || roles.includes("Maintenance Supervisor");
}

if (typeof frappe !== "undefined") {
    frappe.pages["ccpc-lubrication"].on_page_load = function(wrapper) {
        const page = frappe.ui.make_app_page({parent:wrapper,title:__("Lubrication Management"),single_column:true});
        const body = $("<div class='p-3'></div>").appendTo(page.body);
        const canSave = ccpcPMCanSave(frappe.user_roles);
        const canPlan = frappe.user_roles.includes("Maintenance Supervisor");
        $("<p class='text-muted'></p>").text(__("Print one departmental worklist. Record only work actually performed, after paper supervisor sign-off.")).appendTo(body);
        const filters = $("<div class='row'></div>").appendTo(body);
        const field = (label, input) => {
            const box = $("<div class='col-12 col-md-6 col-lg-3 form-group'></div>").appendTo(filters);
            $("<label></label>").text(__(label)).appendTo(box);
            return input.addClass("form-control").appendTo(box);
        };
        const scope = field("Company / Department",$("<select></select>"));
        const category = field("Activity",$("<select></select>"));
        PM_CATEGORIES.forEach(x=>$("<option></option>").val(x).text(x).appendTo(category));
        const through = field("Due through",$("<input type='date'>")).val(frappe.datetime.get_today());
        const section = field("Section (optional exact name)",$("<input type='text'>"));
        const refreshScopes = $("<button type='button' class='btn btn-default mr-2'></button>").text(__("Refresh departments")).appendTo(body);
        const load = $("<button type='button' class='btn btn-primary mr-2'></button>").text(__("Load due list")).appendTo(body);
        const print = $("<button type='button' class='btn btn-default'></button>").text(__("Print due list")).appendTo(body);
        const setup = $("<button type='button' class='btn btn-default ml-2'></button>").text(__("New lubrication schedule")).appendTo(body).toggle(canPlan);
        const status = $("<p class='mt-3'></p>").attr("aria-live","polite").appendTo(body);
        const result = $("<div></div>").appendTo(body);
        let scopes = [], report = null, entries = new Map(), busy = false, epoch = 0;
        const inputs = scope.add(category).add(through).add(section);
        const call = async (name,args={}) => (await frappe.call({
            method:PM_API+name,type:"POST",args,freeze:true
        })).message;
        const setBusy = flag => {
            busy=flag;
            inputs.add(refreshScopes).add(load).add(setup).prop("disabled",flag);
            result.find("input,button").prop("disabled",flag || !canSave);
            print.prop("disabled",flag || !report);
        };
        const invalidate = () => { epoch++; report=null; entries.clear(); result.empty(); print.prop("disabled",true); };
        inputs.on("input change",invalidate);
        const args = () => {
            const pair = scope.val() === "" || scope.val()==null ? null : scopes[Number(scope.val())];
            if (!pair || !through.val()) throw Error("Select department and due date.");
            return {...pair,category:category.val(),through:through.val(),
                include_overdue:"true",section:section.val().trim() || null};
        };
        const refresh = async () => {
            invalidate();
            setBusy(true);
            try {
                scopes=await call("list_scopes");
                if (!Array.isArray(scopes)) throw Error("Invalid scope response");
                scope.empty();
                $("<option></option>").val("").text(__("Select department")).appendTo(scope);
                scopes.forEach((s,i)=>$("<option></option>").val(String(i)).text(s.company+" / "+s.department).appendTo(scope));
                status.text(__("Select an authorized department."));
            } catch (_) { scopes=[];scope.empty();status.text(__("No PM review scope available.")); }
            finally {setBusy(false);}
        };
        const render = () => {
            result.empty();
            if (!report) return;
            $("<h5></h5>").text(report.category+" — "+report.rows.length+" "+__("outstanding activities")).appendTo(result);
            if (report.unavailable_count) $("<p class='text-warning'></p>").text(report.unavailable_count+" "+__("unavailable schedules need review.")).appendTo(result);
            const controls=$("<div class='d-flex flex-wrap align-items-center mb-3'></div>").appendTo(result);
            const common=$("<input type='date' class='form-control mr-2' style='width:auto'>").attr("aria-label",__("Common actual completion date")).attr("max",report.as_of).appendTo(controls);
            const apply=$("<button type='button' class='btn btn-default mr-2'></button>").text(__("Apply date to selected")).appendTo(controls);
            const count=$("<span class='mr-2'></span>").appendTo(controls);
            const groups=ccpcPMGroups(report.rows);
            const rowInputs=new Map();
            const updateCount=()=>count.text(Array.from(entries.values()).filter(e=>e.selected).length+" "+__("selected activities"));
            $("<p class='text-muted'></p>").text(groups.length+" "+__("equipment due. Select all only when every listed task is finished.")).appendTo(result);
            for(const group of groups){
                const first=group[0];
                const panel=$("<div class='border rounded p-2 mb-2'></div>").appendTo(result);
                const header=$("<div class='d-flex flex-wrap align-items-center'></div>").appendTo(panel);
                const all=$("<input type='checkbox' class='mr-2'>").attr("aria-label",__("Select all due activities for")+" "+first.equipment_number).appendTo(header);
                $("<strong class='mr-2'></strong>").text(first.equipment_number+" — "+first.equipment_description).appendTo(header);
                $("<span class='text-muted mr-2'></span>").text(group.length+" "+__("due activities")).appendTo(header);
                const groupDate=$("<input type='date' class='form-control mr-2' style='width:auto'>").attr("max",report.as_of).attr("aria-label",__("Equipment actual completion date")+" "+first.equipment_number).appendTo(header);
                const setDate=$("<button type='button' class='btn btn-default btn-sm'></button>").text(__("Apply to selected")).appendTo(header);
                const details=$("<details class='mt-2'></details>").appendTo(panel).prop("open",group.length===1);
                $("<summary></summary>").text(__("View due tasks / partial completion")).appendTo(details);
                const table=$("<table class='table table-bordered table-sm mt-2'></table>").appendTo($("<div class='table-responsive'></div>").appendTo(details));
                const head=$("<tr></tr>").appendTo($("<thead></thead>").appendTo(table));
                ["Select","Point / group","Lubricant","Required quantity","Due","Actual completion date","Remarks (optional)"].forEach(x=>$("<th></th>").text(__(x)).appendTo(head));
                const tbody=$("<tbody></tbody>").appendTo(table);
                const sync=()=>{
                    const state=ccpcPMGroupState(group,entries);
                    all.prop("checked",state.all).prop("indeterminate",state.partial);
                    updateCount();
                };
                for(const row of group){
                    const entry={selected:false,date:""};
                    entries.set(row.schedule,entry);
                    const tr=$("<tr></tr>").appendTo(tbody);
                    const check=$("<input type='checkbox'>").attr("aria-label",__("Select")+": "+row.maintenance_point).appendTo($("<td></td>").appendTo(tr));
                    [row.maintenance_point,
                        [row.lubricant,row.lubricant_specification].filter(Boolean).join(" / "),
                        row.planned_quantity==null||!row.quantity_uom?__("Not configured — confirm before servicing"):row.planned_quantity+" "+row.quantity_uom,
                        row.due+(row.overdue?" ("+__("Overdue")+")":"")].forEach(x=>$("<td></td>").text(x||"").appendTo(tr));
                    const date=$("<input type='date' class='form-control'>").attr("max",report.as_of).attr("aria-label",__("Actual completion date")+": "+row.maintenance_point).appendTo($("<td></td>").appendTo(tr));
                    const remarks=$("<input type='text' class='form-control' maxlength='2000'>").attr("aria-label",__("Remarks")+": "+row.maintenance_point).appendTo($("<td></td>").appendTo(tr));
                    remarks.on("input",()=>{entry.remarks=remarks.val();});
                    rowInputs.set(row.schedule,{date,check});
                    check.on("change",()=>{entry.selected=check.prop("checked");sync();});
                    date.on("input change",()=>{entry.date=date.val();});
                }
                all.on("change",()=>{
                    ccpcPMSetGroup(group,entries,all.prop("checked"),groupDate.val());
                    for(const row of group){
                        const e=entries.get(row.schedule), ui=rowInputs.get(row.schedule);
                        ui.check.prop("checked",e.selected);ui.date.val(e.date);
                    }
                    sync();
                });
                setDate.on("click",()=>{
                    if(!groupDate.val())return;
                    for(const row of group){
                        const e=entries.get(row.schedule);
                        if(e.selected){e.date=groupDate.val();rowInputs.get(row.schedule).date.val(e.date);}
                    }
                });
                sync();
            }
            updateCount();
            apply.on("click",()=>{
                if(!common.val())return;
                for(const [key,e] of entries) if(e.selected){e.date=common.val();rowInputs.get(key).date.val(e.date);}
            });
            if (!canSave) {controls.hide();result.find("input,button").prop("disabled",true);return;}
            const save=$("<button type='button' class='btn btn-primary'></button>").text(__("Save selected completions")).appendTo(result);
            save.on("click",async()=>{
                if(busy||!report)return;
                let selected, current;
                try {selected=ccpcPMSelected(report.rows,entries,report.as_of);current=args();}
                catch(e){status.text(e.message);return;}
                const confirmed=await new Promise(resolve=>frappe.confirm(
                    __("Save only the selected completed activities?"),()=>resolve(true),()=>resolve(false)));
                if(!confirmed||busy||!report)return;
                // Revalidate after confirmation; no retry against newly loaded cycles.
                try {if(JSON.stringify(selected)!==JSON.stringify(ccpcPMSelected(report.rows,entries,report.as_of))
                    || JSON.stringify(current)!==JSON.stringify(args())) throw Error("Selection changed. Review and save again.");}
                catch(e){status.text(e.message);return;}
                setBusy(true);
                try {
                    const saved=await call("save_completions",{company:current.company,department:current.department,
                        category:current.category,rows:JSON.stringify(selected)});
                    if(!Array.isArray(saved)||saved.length!==selected.length ||
                        new Set(saved.map(x=>x.schedule)).size!==selected.length ||
                        selected.some(x=>!saved.some(y=>y.schedule===x.schedule&&y.occurrence&&y.next_due)))
                        throw Error("Unconfirmed completion response");
                    invalidate();
                    status.text(saved.length+" "+__("activities saved. Reloading due list."));
                    await loadReport();
                } catch (_) {
                    invalidate();status.text(__("Save result uncertain or rejected. Reload the due list before trying again."));
                } finally {setBusy(false);}
            });
        };
        const loadReport=async()=>{
            invalidate();const token=epoch;
            let current;
            try{current=args();}catch(e){status.text(e.message);return;}
            setBusy(true);
            try{
                const data=await call("get_worklist",current);
                if(token!==epoch)return;
                if(!data||!Array.isArray(data.rows))throw Error("Invalid response");
                report=data;render();status.text(__("Due list loaded."));
            }catch(_){invalidate();status.text(__("Unable to load authorized worklist."));}
            finally{setBusy(false);if(!canSave)result.find("input").prop("disabled",true);}
        };
        setup.on("click",()=>{
            if(busy||!canPlan)return;
            let current;
            try{current=args();}catch(e){status.text(e.message);return;}
            let submitting=false;
            const dialog=new frappe.ui.Dialog({
                title:__("New lubrication schedule"),
                fields:[
                    {fieldtype:"Data",fieldname:"company_label",label:__("Company"),default:current.company,read_only:1},
                    {fieldtype:"Data",fieldname:"department_label",label:__("Department"),default:current.department,read_only:1},
                    {fieldtype:"Link",fieldname:"equipment",label:__("Equipment"),options:"Equipment Registry",reqd:1,
                        get_query:()=>({filters:{company:current.company,department:current.department,status:"Active"}})},
                    {fieldtype:"Select",fieldname:"category",label:__("Activity"),options:PM_CATEGORIES.join("\n"),default:current.category,reqd:1},
                    {fieldtype:"Data",fieldname:"maintenance_point",label:__("Lubrication point / servicing group"),reqd:1},
                    {fieldtype:"Small Text",fieldname:"task_description",label:__("Task description"),reqd:1},
                    {fieldtype:"Small Text",fieldname:"instruction_reference",label:__("Approved instruction / quantity record reference"),reqd:1},
                    {fieldtype:"Link",fieldname:"lubricant",label:__("Lubricant Item (optional)"),options:"Item",get_query:()=>({filters:{disabled:0}})},
                    {fieldtype:"Data",fieldname:"lubricant_specification",label:__("Approved lubricant specification")},
                    {fieldtype:"Float",fieldname:"planned_quantity",label:__("Approved total quantity per activity / group"),precision:3,reqd:1},
                    {fieldtype:"Link",fieldname:"quantity_uom",label:__("Quantity unit"),options:"UOM",reqd:1},
                    {fieldtype:"Select",fieldname:"recurrence_mode",label:__("Recurrence"),options:"\nFixed Anchor\nCompletion Based",reqd:1},
                    {fieldtype:"Int",fieldname:"interval_count",label:__("Interval"),reqd:1},
                    {fieldtype:"Select",fieldname:"interval_unit",label:__("Interval unit"),options:"\nDays\nWeeks\nMonths\nYears",reqd:1},
                    {fieldtype:"Date",fieldname:"first_due",label:__("Approved first due date"),reqd:1},
                    {fieldtype:"Date",fieldname:"earliest_completion",label:__("Earliest permitted actual completion date"),reqd:1}
                ],
                primary_action_label:__("Create schedule"),
                primary_action:async values=>{
                    if(submitting||busy)return;
                    if(!values.lubricant&&!values.lubricant_specification){
                        frappe.msgprint(__("Enter an approved lubricant Item or specification."));return;
                    }
                    if(!(Number(values.planned_quantity)>0)||!values.quantity_uom||
                        !Number.isInteger(Number(values.interval_count))||Number(values.interval_count)<1){
                        frappe.msgprint(__("Enter positive approved quantity, unit and interval."));return;
                    }
                    const {company_label,department_label,...details}=values;
                    details.interval_count=Number(details.interval_count);
                    details.planned_quantity=Number(details.planned_quantity);
                    submitting=true;dialog.get_primary_btn().prop("disabled",true);setBusy(true);
                    try{
                        const name=await call("setup_schedule",{company:current.company,department:current.department,
                            details:JSON.stringify(details)});
                        if(typeof name!=="string"||!name.startsWith("PM-S-"))throw Error("Unconfirmed setup response");
                        dialog.hide();invalidate();
                        status.text(__("Schedule created. Reload the due list to view it when due."));
                    }catch(_){
                        dialog.hide();invalidate();
                        status.text(__("Schedule setup rejected or result uncertain. Review the equipment schedule before retrying."));
                    }finally{setBusy(false);}
                }
            });
            dialog.show();
        });
        load.on("click",loadReport);refreshScopes.on("click",refresh);
        print.on("click",async()=>{
            if(busy||!report)return;
            let current;
            try{current=args();}catch(e){status.text(e.message);return;}
            const win=window.open("","_blank");
            if(!win){status.text(__("Allow pop-ups to print."));return;}
            win.opener=null;
            setBusy(true);
            try{
                const html=await call("print_worklist",current);
                if(typeof html!=="string"||!html.startsWith("<!doctype html>"))throw Error("Invalid print");
                win.document.open();win.document.write(html);win.document.close();win.focus();win.print();
            }catch(_){win.close();status.text(__("Unable to prepare printable report."));}
            finally{setBusy(false);if(!canSave)result.find("input").prop("disabled",true);}
        });
        refresh();
    };
}
if(typeof module!=="undefined"&&module.exports)module.exports={ccpcPMSelected,ccpcPMGroups,ccpcPMSetGroup,ccpcPMGroupState,ccpcPMCanSave};

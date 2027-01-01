/* Routine PM: explicit selection, individual dates, no electronic approval. */
const PM_API = "ccpcerp.ccpc_erp.pm_api.";
const PM_CATEGORIES = ["Greasing", "Change Oil", "Motor Greasing"];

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

if (typeof frappe !== "undefined") {
    frappe.pages["ccpc-lubrication"].on_page_load = function(wrapper) {
        const page = frappe.ui.make_app_page({parent:wrapper,title:__("Lubrication Management"),single_column:true});
        const body = $("<div class='p-3'></div>").appendTo(page.body);
        const canSave = frappe.user_roles.includes("Lubrication Personnel");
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
        const status = $("<p class='mt-3'></p>").attr("aria-live","polite").appendTo(body);
        const result = $("<div></div>").appendTo(body);
        let scopes = [], report = null, entries = new Map(), busy = false, epoch = 0;
        const inputs = scope.add(category).add(through).add(section);
        const call = async (name,args={}) => (await frappe.call({
            method:PM_API+name,type:"POST",args,freeze:true
        })).message;
        const setBusy = flag => {
            busy=flag;
            inputs.add(refreshScopes).add(load).prop("disabled",flag);
            result.find("input,button").prop("disabled",flag);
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
            const table=$("<table class='table table-bordered table-sm'></table>").appendTo($("<div class='table-responsive'></div>").appendTo(result));
            const head=$("<tr></tr>").appendTo($("<thead></thead>").appendTo(table));
            ["Select","Equipment","Description","Point","Lubricant","Required quantity","Due","Actual completion date","Remarks (optional)"].forEach(x=>$("<th></th>").text(__(x)).appendTo(head));
            const tbody=$("<tbody></tbody>").appendTo(table);
            const rowInputs=new Map();
            const updateCount=()=>count.text(Array.from(entries.values()).filter(e=>e.selected).length+" "+__("selected"));
            for(const row of report.rows) {
                const entry={selected:false,date:""};
                entries.set(row.schedule,entry);
                const tr=$("<tr></tr>").appendTo(tbody);
                const check=$("<input type='checkbox'>").attr("aria-label",__("Select")+": "+row.equipment_number+" "+row.maintenance_point).appendTo($("<td></td>").appendTo(tr));
                [row.equipment_number,row.equipment_description,row.maintenance_point,
                    [row.lubricant,row.lubricant_specification].filter(Boolean).join(" / "),
                    row.planned_quantity==null||!row.quantity_uom?__("Not configured — confirm before servicing"):row.planned_quantity+" "+row.quantity_uom,
                    row.due+(row.overdue?" ("+__("Overdue")+")":"")].forEach(x=>$("<td></td>").text(x||"").appendTo(tr));
                const date=$("<input type='date' class='form-control'>").attr("max",report.as_of).attr("aria-label",__("Actual completion date")+": "+row.equipment_number+" "+row.maintenance_point).appendTo($("<td></td>").appendTo(tr));
                const remarks=$("<input type=\'text\' class=\'form-control\' maxlength=\'2000\'>").attr("aria-label",__("Remarks")+": "+row.equipment_number+" "+row.maintenance_point).appendTo($("<td></td>").appendTo(tr));
                remarks.on("input",()=>{entry.remarks=remarks.val();});
                rowInputs.set(row.schedule,date);
                check.on("change",()=>{entry.selected=check.prop("checked");updateCount();});
                date.on("input change",()=>{entry.date=date.val();});
            }
            updateCount();
            apply.on("click",()=>{
                if(!common.val())return;
                for(const [key,e] of entries) if(e.selected){e.date=common.val();rowInputs.get(key).val(e.date);}
            });
            if (!canSave) {controls.hide();tbody.find("input").prop("disabled",true);return;}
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
if(typeof module!=="undefined"&&module.exports)module.exports={ccpcPMSelected};

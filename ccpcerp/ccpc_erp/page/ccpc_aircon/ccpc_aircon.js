/* Physical unit aircon management. Each building save is one atomic request. */
const AC_API="ccpcerp.ccpc_erp.aircon_api.";
function ccpcACCanSave(roles) {
    return roles.includes("Maintenance Supervisor") || roles.includes("Aircon Maintenance Personnel");
}
function ccpcACSelected(rows, entries, today, location) {
    const seen=new Set(), result=[];
    for(const row of rows){
        if(!row.schedule || seen.has(row.schedule))throw Error("Invalid or duplicate schedule.");
        seen.add(row.schedule);
        if(row.physical_location!==location || !entries.get(row.schedule)?.selected)continue;
        const e=entries.get(row.schedule);
        if(!/^\d{4}-\d{2}-\d{2}$/.test(e.date)||e.date>today)throw Error("Enter each actual cleaning date.");
        if(!row.equipment_asset_assignment||!row.equipment||!Number.isInteger(row.occurrence_sequence)
            ||!Number.isInteger(row.revision))throw Error("Invalid installation evidence.");
        result.push({schedule:row.schedule,assignment:row.equipment_asset_assignment,equipment:row.equipment,
            sequence:row.occurrence_sequence,revision:row.revision,due:row.next_due,
            completed_on:e.date,remarks:(e.remarks||"").trim()});
    }
    if(!result.length||result.length>200)throw Error("Select 1 to 200 completed units in this building.");
    return result;
}

if(typeof frappe!=="undefined"){
    frappe.pages["ccpc-aircon"].on_page_load=function(wrapper){
        const page=frappe.ui.make_app_page({parent:wrapper,title:__("Aircon Management"),single_column:true});
        const body=$("<div class='p-3'></div>").appendTo(page.body);
        const canSave=ccpcACCanSave(frappe.user_roles);
        const canPlan=frappe.user_roles.includes("Maintenance Supervisor");
        $("<p class='text-muted'></p>").text(__("Print the servicing checklist. Record only actual completed work after paper verification.")).appendTo(body);
        const filters=$("<div class='row'></div>").appendTo(body);
        const field=(label,input)=>{
            const box=$("<div class='col-md-3 form-group'></div>").appendTo(filters);
            $("<label></label>").text(__(label)).appendTo(box);
            return input.addClass("form-control").appendTo(box);
        };
        const company=field("Company",$("<select></select>"));
        const locations=field("Physical locations (select one or more)",$("<select multiple size='4'></select>"));
        const through=field("Due through",$("<input type='date'>")).val(frappe.datetime.get_today());
        const room=field("Office / Room (optional)",$("<input type='text' maxlength='140'>"));
        const button=(label,parent,primary=false)=>$("<button type='button'></button>")
            .addClass(primary?"btn btn-primary mr-2 mb-2":"btn btn-default mr-2 mb-2").text(__(label)).appendTo(parent);
        const refresh=button("Refresh locations",body),load=button("Load due list",body,true),
            print=button("Print checklist",body),setup=button("New cleaning schedule",body).toggle(canPlan);
        const status=$("<p aria-live='polite' class='mt-2'></p>").appendTo(body),result=$("<div></div>").appendTo(body);
        const call=async(name,args={})=>(await frappe.call({method:AC_API+name,type:"POST",args,freeze:true})).message;
        let scopes=[],report=null,entries=new Map(),busy=false;
        const inputs=company.add(locations).add(through).add(room);
        function invalidate(){report=null;entries.clear();result.empty();print.prop("disabled",true);}
        function setBusy(flag){
            busy=flag;
            inputs.add(refresh).add(load).add(setup).prop("disabled",flag);
            print.prop("disabled",flag||!report);
            result.find("input,button").prop("disabled",flag||!canSave);
        }
        function args(){
            const selected=locations.val()||[];
            if(!company.val()||!selected.length||!through.val())throw Error("Select company, locations and due date.");
            return {company:company.val(),locations:JSON.stringify(selected),through:through.val(),room:room.val().trim()||null};
        }
        function fillLocations(){
            locations.empty();
            scopes.filter(s=>s.company===company.val()).forEach(s=>$("<option></option>").val(s.physical_location).text(s.physical_location).appendTo(locations));
            invalidate();
        }
        company.on("change",fillLocations);
        locations.add(through).add(room).on("input change",invalidate);
        async function refreshScopes(){
            invalidate();setBusy(true);
            try{
                scopes=await call("list_scopes");
                if(!Array.isArray(scopes))throw Error("Invalid scope response");
                company.empty();
                for(const c of [...new Set(scopes.map(s=>s.company))])$("<option></option>").val(c).text(c).appendTo(company);
                fillLocations();status.text(__("Select authorized physical locations."));
            }catch(_){scopes=[];company.empty();locations.empty();status.text(__("No authorized aircon scope available."));}
            finally{setBusy(false);}
        }
        function render(){
            result.empty();entries.clear();
            $("<h5></h5>").text(report.rows.length+" "+__("outstanding aircon units")).appendTo(result);
            for(const location of report.locations){
                const rows=report.rows.filter(r=>r.physical_location===location);
                if(!rows.length)continue;
                const group=$("<div class='border rounded p-3 mb-3'></div>").appendTo(result);
                $("<h5></h5>").text(location).appendTo(group);
                const table=$("<table class='table table-bordered table-sm'></table>").appendTo($("<div class='table-responsive'></div>").appendTo(group));
                const header=$("<tr></tr>").appendTo($("<thead></thead>").appendTo(table));
                for(const label of ["Done","Equipment / Unit","Description","Room","Frequency","Due date","Date performed","Remarks"])
                    $("<th></th>").text(__(label)).appendTo(header);
                const tbody=$("<tbody></tbody>").appendTo(table);
                const rowElements=new Map();
                for(const row of rows){
                    const entry={selected:false,date:"",remarks:""};entries.set(row.schedule,entry);
                    const tr=$("<tr></tr>").appendTo(tbody);
                    rowElements.set(row.schedule,tr);
                    const cell=()=> $("<td></td>").appendTo(tr);
                    $("<input type='checkbox'>").attr("aria-label",__("Completed")+" "+row.operational_asset)
                        .appendTo(cell()).on("change",function(){entry.selected=this.checked;});
                    cell().text(row.equipment+" / "+row.operational_asset);
                    cell().text(row.equipment_description||"");
                    cell().text(row.room||row.physical_location);
                    cell().text("Every "+row.interval_count+" "+row.interval_unit);
                    cell().text(row.next_due);
                    $("<input type='date' class='form-control'>").attr("max",frappe.datetime.get_today()).appendTo(cell())
                        .on("change",function(){entry.date=this.value;});
                    $("<input type='text' maxlength='140' class='form-control'>").appendTo(cell())
                        .on("input",function(){entry.remarks=this.value;});
                }
                if(!canSave)continue;
                const paper=$("<input class='form-control mb-2' maxlength='140' placeholder='Paper reference (optional)'>").appendTo(group);
                button("Save selected completions — this building",group,true).on("click",async()=>{
                    if(busy||!report)return;
                    let selected;
                    try{selected=ccpcACSelected(report.rows,entries,frappe.datetime.get_today(),location);}
                    catch(e){status.text(e.message);return;}
                    setBusy(true);
                    try{
                        const saved=await call("save_completions",{company:report.company,physical_location:location,
                            rows:JSON.stringify(selected),paper_reference:paper.val().trim()||null});
                        if(!Array.isArray(saved)||saved.length!==selected.length)throw Error("Unexpected save result");
                        // Never silently discard pending selections in other buildings.
                        for(const row of selected){
                            entries.delete(row.schedule);
                            rowElements.get(row.schedule)?.remove();
                        }
                        report.rows=report.rows.filter(r=>!selected.some(s=>s.schedule===r.schedule));
                        if(!report.rows.some(r=>r.physical_location===location))group.remove();
                        result.children("h5").first().text(report.rows.length+" "+__("remaining loaded aircon units"));
                        status.text(saved.length+" "+__("completions saved. Reload to see updated due dates; unfinished selections remain."));
                    }catch(_){status.text(__("Save not confirmed. Reload before retrying if the connection was interrupted."));}
                    finally{setBusy(false);}
                });
            }
        }
        refresh.on("click",refreshScopes);
        load.on("click",async()=>{
            if(busy)return;let query;
            try{query=args();}catch(e){status.text(e.message);return;}
            invalidate();setBusy(true);
            try{
                const data=await call("get_worklist",query);
                if(!data||!Array.isArray(data.rows)||!Array.isArray(data.locations))throw Error("Invalid worklist");
                report=data;render();status.text(__("Due list loaded."));
            }catch(_){invalidate();status.text(__("Unable to load authorized worklist."));}
            finally{setBusy(false);}
        });
        print.on("click",async()=>{
            if(busy||!report)return;
            const win=window.open("","_blank");
            if(!win){status.text(__("Allow print popups."));return;}
            win.opener=null;setBusy(true);
            try{
                const html=await call("print_worklist",args());
                if(typeof html!=="string"||!html.startsWith("<!doctype html>"))throw Error("Invalid print report");
                win.document.open();win.document.write(html);win.document.close();win.focus();win.print();
            }catch(_){win.close();status.text(__("Unable to prepare checklist."));}
            finally{setBusy(false);}
        });
        setup.on("click",async()=>{
            if(busy||!canPlan)return;
            const selected=locations.val()||[],c=company.val();
            if(!c||selected.length!==1){status.text(__("Select exactly one building for schedule setup."));return;}
            const loc=selected[0];setBusy(true);
            try{
                const candidates=await call("list_setup_candidates",{company:c,physical_location:loc});
                if(!Array.isArray(candidates)||!candidates.length){status.text(__("No unscheduled installed aircon units."));return;}
                const d=new frappe.ui.Dialog({title:__("New aircon cleaning schedule"),fields:[
                    {fieldname:"unit",label:__("Installed unit (select)"),fieldtype:"Select",options:candidates.map((r,i)=>String(i+1)+": "+r.equipment+" / "+r.operational_asset+" / "+(r.room||loc)).join("\n"),reqd:1},
                    {fieldname:"first_due",label:__("First due"),fieldtype:"Date",reqd:1},
                    {fieldname:"earliest_completion",label:__("Earliest allowed completion"),fieldtype:"Date",reqd:1},
                    {fieldname:"interval_count",label:__("Every"),fieldtype:"Int",reqd:1},
                    {fieldname:"interval_unit",label:__("Interval unit"),fieldtype:"Select",options:"Days\nWeeks\nMonths\nYears",default:"Months",reqd:1},
                    {fieldname:"recurrence_mode",label:__("Recurrence"),fieldtype:"Select",options:"Completion Based\nFixed Anchor",default:"Completion Based",reqd:1}
                ],primary_action_label:__("Create schedule"),primary_action:async(v)=>{
                    const index=Number(String(v.unit).split(":")[0])-1,row=candidates[index];
                    if(!row||!Number.isInteger(v.interval_count)||v.interval_count<1){frappe.msgprint(__("Select a unit and valid interval."));return;}
                    d.get_primary_btn().prop("disabled",true);
                    try{
                        await call("setup_schedule",{company:c,physical_location:loc,details:JSON.stringify({
                            equipment:row.equipment,operational_asset:row.operational_asset,assignment:row.assignment,
                            first_due:v.first_due,earliest_completion:v.earliest_completion,interval_count:v.interval_count,
                            interval_unit:v.interval_unit,recurrence_mode:v.recurrence_mode})});
                        d.hide();invalidate();status.text(__("Schedule created. Reload due list."));
                    }catch(_){frappe.msgprint(__("Schedule not confirmed. Reload candidates before retrying."));}
                    finally{d.get_primary_btn().prop("disabled",false);}
                }});d.show();
            }catch(_){status.text(__("Unable to load schedule candidates."));}
            finally{setBusy(false);}
        });
        refreshScopes();
    };
}
if(typeof module!=="undefined"&&module.exports)module.exports={ccpcACCanSave,ccpcACSelected};

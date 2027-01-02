const test=require("node:test");
const assert=require("node:assert/strict");
const {ccpcACCanSave,ccpcACSelected}=require("./ccpc_aircon.js");
const today="2027-01-02";
const row={schedule:"S1",equipment:"AC-1",equipment_asset_assignment:"ASSIGN-1",occurrence_sequence:1,revision:1,next_due:today,physical_location:"Admin"};
test("supervisor and technician only",()=>{
    for(const role of ["Maintenance Supervisor","Aircon Maintenance Personnel"])assert.equal(ccpcACCanSave([role]),true);
    for(const role of ["System Manager","Lubrication Personnel"])assert.equal(ccpcACCanSave([role]),false);
});
test("no implicit completion",()=>assert.throws(()=>ccpcACSelected([row],new Map(),today,"Admin")));
test("selected exact installation only",()=>{
    const entries=new Map([["S1",{selected:true,date:today}],["S2",{selected:true,date:today}]]);
    const selected=ccpcACSelected([row,{...row,schedule:"S2",physical_location:"Staff House"}],entries,today,"Admin");
    assert.deepEqual(selected,[{schedule:"S1",assignment:"ASSIGN-1",equipment:"AC-1",sequence:1,revision:1,due:today,completed_on:today,remarks:""}]);
});
test("reject missing or future date and invalid assignment",()=>{
    for(const date of ["","2027-01-03"])assert.throws(()=>ccpcACSelected([row],new Map([["S1",{selected:true,date}]]),today,"Admin"));
    assert.throws(()=>ccpcACSelected([{...row,equipment_asset_assignment:""}],new Map([["S1",{selected:true,date:today}]]),today,"Admin"));
});
test("duplicate schedule and oversize fail",()=>{
    const e=new Map([["S1",{selected:true,date:today}]]);
    assert.throws(()=>ccpcACSelected([row,row],e,today,"Admin"));
    const rows=Array.from({length:201},(_,i)=>({...row,schedule:"S"+i}));
    assert.throws(()=>ccpcACSelected(rows,new Map(rows.map(r=>[r.schedule,{selected:true,date:today}])),today,"Admin"));
});

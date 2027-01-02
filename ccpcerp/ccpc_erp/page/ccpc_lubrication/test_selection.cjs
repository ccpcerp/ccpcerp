const test = require("node:test");
const assert = require("node:assert/strict");
const {ccpcPMSelected,ccpcPMGroups,ccpcPMSetGroup,ccpcPMGroupState} = require("./ccpc_lubrication.js");
const today="2027-01-05";
const rows=Array.from({length:201},(_,i)=>({schedule:"S"+i,sequence:1,revision:1,due:"2027-01-04"}));
test("no default completion",()=>assert.throws(()=>ccpcPMSelected(rows,new Map(),today)));
test("only selected actual dates",()=>{
    const entries=new Map([["S0",{selected:true,date:"2027-01-04"}],
        ["S1",{selected:false,date:today}],["S2",{selected:true,date:today}]]);
    assert.deepEqual(ccpcPMSelected(rows,entries,today),[
        {schedule:"S0",sequence:1,revision:1,due:"2027-01-04",completed_on:"2027-01-04"},
        {schedule:"S2",sequence:1,revision:1,due:"2027-01-04",completed_on:today}]);
});
test("blank and future dates rejected",()=>{
    for(const date of ["","2027-01-06","Jan 5"])
        assert.throws(()=>ccpcPMSelected(rows,new Map([["S0",{selected:true,date}]]),today));
});
test("bounded selected save",()=>{
    const entries=new Map(rows.map(r=>[r.schedule,{selected:true,date:today}]));
    assert.throws(()=>ccpcPMSelected(rows,entries,today));
    entries.get("S200").selected=false;
    assert.equal(ccpcPMSelected(rows,entries,today).length,200);
});

const groupedRows=Array.from({length:13},(_,i)=>({
    schedule:"G"+i,equipment_number:i<12?"BELT-01":"BELT-02",
    equipment_description:"Synthetic belt",category:"Greasing",section:"Area A",
    sequence:1,revision:1,due:"2027-01-04"
}));
function groupFixture(){
    return {groups:ccpcPMGroups(groupedRows),entries:new Map(groupedRows.map(r=>[r.schedule,{selected:false,date:""}]))};
}
test("equipment grouping preserves due task identities",()=>{
    const {groups}=groupFixture();
    assert.deepEqual(groups.map(g=>g.length),[12,1]);
    assert.deepEqual(groups.flat(),groupedRows);
});
test("one equipment selection and date expands only its due tasks",()=>{
    const {groups,entries}=groupFixture();
    ccpcPMSetGroup(groups[0],entries,true,today);
    assert.equal(ccpcPMSelected(groupedRows,entries,today).length,12);
    assert.equal(entries.get("G12").selected,false);
    assert.deepEqual(ccpcPMGroupState(groups[0],entries),{selected:12,all:true,partial:false});
});
test("partial completion preserves other points and individual dates",()=>{
    const {groups,entries}=groupFixture();
    ccpcPMSetGroup(groups[0],entries,true,today);
    entries.get("G0").selected=false;
    entries.get("G1").date="2027-01-04";
    const selected=ccpcPMSelected(groupedRows,entries,today);
    assert.equal(selected.length,11);
    assert.equal(selected[0].completed_on,"2027-01-04");
    assert.deepEqual(ccpcPMGroupState(groups[0],entries),{selected:11,all:false,partial:true});
    ccpcPMSetGroup(groups[0],entries,false);
    assert.throws(()=>ccpcPMSelected(groupedRows,entries,today));
});
test("group selection without date never supplies a fabricated completion",()=>{
    const {groups,entries}=groupFixture();
    ccpcPMSetGroup(groups[0],entries,true,"");
    assert.throws(()=>ccpcPMSelected(groupedRows,entries,today));
});
test("grouping rejects duplicate and inconsistent worklist identity",()=>{
    assert.throws(()=>ccpcPMGroups([...groupedRows,groupedRows[0]]));
    assert.throws(()=>ccpcPMGroups([groupedRows[0],{...groupedRows[1],category:"Change Oil"}]));
});


test("PMG supervisor inherits lubrication completion UI",()=>{
    const {ccpcPMCanSave}=require("./ccpc_lubrication.js");
    assert.equal(ccpcPMCanSave(["Maintenance Supervisor"]),true);
    assert.equal(ccpcPMCanSave(["Lubrication Personnel"]),true);
    assert.equal(ccpcPMCanSave(["Aircon Maintenance Personnel"]),false);
    assert.equal(ccpcPMCanSave(["System Manager"]),false);
});

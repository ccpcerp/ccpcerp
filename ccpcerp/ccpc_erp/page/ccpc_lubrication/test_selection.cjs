const test = require("node:test");
const assert = require("node:assert/strict");
const {ccpcPMSelected} = require("./ccpc_lubrication.js");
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

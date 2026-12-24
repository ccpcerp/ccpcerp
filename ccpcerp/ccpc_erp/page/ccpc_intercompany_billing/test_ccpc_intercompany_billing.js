const assert = require("node:assert/strict");
const {ccpcBillingActions: actions, ccpcBillingMoney: money, ccpcBillingRequestId: requestId, ccpcBillingColumns: columns} = require("./ccpc_intercompany_billing.js");
const maker="maker@example.invalid", checker="checker@example.invalid", other="other@example.invalid";
const batch={name:"CI-BATCH",owner:maker,approved_by:checker,status:"Draft"};
const invoiced={...batch,status:"Invoiced",sales_invoice:"SI",purchase_invoice:"PI"};
const correction={name:"CI-CORRECTION",status:"Requested",requested_by:maker};
const cases=[
    [null,"preparer",maker,[]],
    [{batch:null},"preparer",maker,["prepare_batch"]],
    [{batch:null},"checker",checker,[]],
    [{batch},"preparer",maker,[]],
    [{batch},"checker",maker,[]],
    [{batch},"checker",checker,["approve_batch"]],
    [{batch:{...batch,status:"Approved"}},"checker",checker,["create_invoice_drafts"]],
    [{batch:{...batch,status:"Approved"}},"checker",other,[]],
    [{batch:{...batch,status:"Approved",sales_invoice:"SI"}},"checker",checker,[]],
    [{batch:{...invoiced,status:"Approved"}},"checker",checker,["post_invoices"]],
    [{batch:invoiced},"preparer",maker,["request_correction"]],
    [{batch:invoiced},"preparer",checker,[]],
    [{batch:invoiced},"checker",checker,[]],
    [{batch:invoiced,correction},"preparer",maker,[]],
    [{batch:invoiced,correction},"checker",other,[]],
    [{batch:invoiced,correction},"checker",checker,["approve_correction"]],
    [{batch:invoiced,correction:{...correction,requested_by:checker}},"checker",checker,[]],
    [{batch:invoiced,correction:{...correction,status:"Approved",approved_by:checker}},"checker",checker,["create_correction_drafts"]],
    [{batch:invoiced,correction:{...correction,status:"Approved",approved_by:other}},"checker",checker,[]],
    [{batch:invoiced,correction:{...correction,status:"Drafted",approved_by:checker,credit_note:"CN"}},"checker",checker,[]],
    [{batch:invoiced,correction:{...correction,status:"Drafted",approved_by:checker,credit_note:"CN",debit_note:"DN"}},"checker",checker,["post_correction"]],
    [{batch:invoiced,correction:{...correction,status:"Posted",approved_by:checker,credit_note:"CN",debit_note:"DN"}},"checker",checker,[]],
    [{batch:null},"preparer","Administrator",[]],
    [{batch:null},"preparer","Guest",[]],
    [{batch:null},"unknown",maker,[]],
];
for (const [context,role,user,expected] of cases) assert.deepEqual(actions(context,role,user),expected);
assert.equal(money(25000),new Intl.NumberFormat("en-PH",{style:"currency",currency:"PHP"}).format(250));
assert.equal(money(undefined),"—");
assert.equal(money(2.5),"—");
const crypto=require("node:crypto").webcrypto;
assert.match(requestId(crypto),/^[a-f0-9]{32}$/);
assert.notEqual(requestId(crypto),requestId(crypto));
assert.equal(requestId({getRandomValues: bytes=>bytes.fill(171)}),"ab".repeat(16));
console.log("CCPC_BILLING_DESK_ACTION_MATRIX_PASS: "+cases.length+" role/state cases three currency checks and three random ID checks");

const frozen={idx:1,posting_date:"2026-12-01",withdrawal_slip:"WS",stock_entry:"SE",stock_entry_detail:"ROW",
    item_code:"ITEM",item_name:"<script>not HTML</script>",quantity:2,stock_uom:"Nos",
    unit_cost_cents:12500,amount_cents:25000,valuation_rate_cents:12500,valuation_amount_cents:25000,
    requesting_department:"Request",requesting_section:"R",work_for_department:"Issuer",work_for_section:"I",equipment:"EQ"};
const cells=Object.fromEntries(columns().map(([label,getter])=>[label,getter(frozen)]));
assert.equal(Object.keys(cells).length,18);
assert.equal(cells["Frozen issue rate"],money(12500));
assert.equal(cells["Billing amount"],money(25000));
assert.equal(cells["Recorded valuation amount"],money(25000));
assert.equal(cells["Quantity"],2);
assert.equal(cells["Description"],frozen.item_name);
console.log("CCPC_BILLING_DESK_FROZEN_COLUMNS_PASS: 18 columns and six mapping checks");

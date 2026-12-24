/* Controlled billing review only. Server is authoritative for every action. */
const CCPC_BILLING_API = "ccpcerp.ccpc_erp.intercompany_billing_api.";

function ccpcBillingActions(context, role, user) {
    if (!context || !user || ["Administrator", "Guest"].includes(user)) return [];
    const batch = context.batch;
    const correction = context.correction;
    if (!batch) return role === "preparer" ? ["prepare_batch"] : [];
    if (role === "preparer") {
        return batch.status === "Invoiced" && !correction && batch.approved_by !== user
            ? ["request_correction"] : [];
    }
    if (role !== "checker") return [];
    if (batch.status === "Draft" && batch.owner !== user) return ["approve_batch"];
    if (batch.approved_by !== user) return [];
    if (batch.status === "Approved") {
        if (!batch.sales_invoice && !batch.purchase_invoice) return ["create_invoice_drafts"];
        if (batch.sales_invoice && batch.purchase_invoice) return ["post_invoices"];
        return [];
    }
    if (batch.status !== "Invoiced" || !correction || correction.requested_by === user) return [];
    if (correction.status === "Requested") return ["approve_correction"];
    if (correction.approved_by !== user) return [];
    if (correction.status === "Approved" && !correction.credit_note && !correction.debit_note)
        return ["create_correction_drafts"];
    if (correction.status === "Drafted" && correction.credit_note && correction.debit_note)
        return ["post_correction"];
    return [];
}

function ccpcBillingRequestId(cryptoProvider) {
    // getRandomValues also works on HTTP LAN sites; never use Math.random.
    const bytes=new Uint8Array(16);
    cryptoProvider.getRandomValues(bytes);
    return Array.from(bytes, byte=>byte.toString(16).padStart(2,"0")).join("");
}

function ccpcBillingMoney(cents) {
    if (!Number.isSafeInteger(cents)) return "—";
    return new Intl.NumberFormat("en-PH", {style: "currency", currency: "PHP"}).format(cents / 100);
}

if (typeof frappe !== "undefined") {
    frappe.pages["ccpc-intercompany-billing"].on_page_load = function(wrapper) {
        const page = frappe.ui.make_app_page({
            parent: wrapper, title: __("CCPC Intercompany Billing"), single_column: true,
        });
        const body = $("<div class='p-3'></div>").appendTo(page.body);
        $("<p class='text-muted'></p>").text(__("Monthly consumed-material recharge. Billing only; no stock return. Full correction requires both original invoices to be completely unpaid.")).appendTo(body);
        const user = frappe.session.user;
        const roles = [];
        if (frappe.user_roles.includes("CCPC Billing Preparer")) roles.push(["preparer", "Billing Preparer"]);
        if (frappe.user_roles.includes("Finance Controller")) roles.push(["checker", "Finance Controller"]);
        if (!roles.length || ["Administrator", "Guest"].includes(user) || frappe.user_roles.includes("Stockroom Personnel")) {
            $("<p></p>").text(__("A named billing actor with both Company permissions is required.")).appendTo(body);
            return;
        }

        const filters = $("<div class='row'></div>").appendTo(body);
        const field = (id, label, input) => {
            const group = $("<div class='col-12 col-md-6 col-lg-3 form-group'></div>").appendTo(filters);
            $("<label></label>").attr("for", id).text(__(label)).appendTo(group);
            input.attr("id", id).addClass("form-control").appendTo(group);
            return input;
        };
        const issuing = field("ccpc-billing-issuer", "Issuing Company", $("<input type='text' maxlength='140' autocomplete='off'>"));
        const requesting = field("ccpc-billing-requester", "Requesting Company", $("<input type='text' maxlength='140' autocomplete='off'>"));
        const month = field("ccpc-billing-month", "Billing month", $("<input type='month'>")).val(frappe.datetime.get_today().slice(0,7));
        const role = field("ccpc-billing-role", "Act as", $("<select></select>"));
        roles.forEach(([value,label]) => $("<option></option>").val(value).text(__(label)).appendTo(role));
        $("<p class='text-muted small'></p>").text(__("Enter exact Company names. The server verifies both permissions and review scope.")).appendTo(body);
        const load = $("<button type='button' class='btn btn-primary'></button>").text(__("Load billing status")).appendTo(body);
        const status = $("<p class='mt-3'></p>").attr("aria-live","polite").appendTo(body);
        const result = $("<div class='mt-3'></div>").appendTo(body);
        let epoch = 0, busy = false, context = null;
        const scope = () => ({issuing: issuing.val().trim(), requesting: requesting.val().trim(),
            month: month.val() ? month.val()+"-01" : "", actor_role: role.val()});
        const inputs = issuing.add(requesting).add(month).add(role);
        const invalidate = () => { epoch++; context=null; result.empty(); status.text(""); };
        inputs.on("input change", invalidate);
        const setBusy = value => {
            busy=value;
            inputs.prop("disabled",value);
            load.prop("disabled",value);
            result.find("button").prop("disabled",value);
        };
        const call = async (action,args) => (await frappe.call({
            method: CCPC_BILLING_API+action, type:"POST", args, freeze:true,
            freeze_message: __("Checking authorized billing evidence"),
        })).message;
        const fact = (list,label,value) => {
            $("<dt></dt>").text(__(label)).appendTo(list);
            $("<dd></dd>").text(value ?? "—").appendTo(list);
        };
        const labels = {
            prepare_batch:"Prepare monthly batch", approve_batch:"Approve billing batch",
            create_invoice_drafts:"Create paired invoice drafts", post_invoices:"Post both invoices",
            request_correction:"Request full billing correction", approve_correction:"Approve correction",
            create_correction_drafts:"Create Credit/Debit Note drafts", post_correction:"Post both correction notes",
        };
        const confirmations = {
            prepare_batch:"Freeze all eligible material issues in this Company pair and month?",
            approve_batch:"Approve the frozen closed-month billing evidence as independent Finance checker?",
            create_invoice_drafts:"Create both native invoice drafts? No ledger posting yet.",
            post_invoices:"Submit both native invoices and post both Companies' financial ledgers?",
            request_correction:"Request a full billing-only correction of both original invoices?",
            approve_correction:"Independently approve this full unpaid billing correction?",
            create_correction_drafts:"Create both native Credit and Debit Note drafts without stock movement?",
            post_correction:"Submit both correction notes and reverse both original invoice balances? No stock movement.",
        };
        const ask = message => new Promise(resolve => frappe.confirm(__(message),()=>resolve(true),()=>resolve(false)));
        const refresh = async () => {
            const selected=scope(), current=++epoch;
            context=null; result.empty();
            if (!selected.issuing || !selected.requesting || selected.issuing===selected.requesting ||
                !selected.month || !selected.actor_role) {
                status.text(__("Select two distinct Companies, a month and a role."));
                return;
            }
            setBusy(true);
            try {
                const value=await call("get_billing_context",selected);
                if (current!==epoch) return;
                context=value;
                render();
                status.text(__("Authorized billing status loaded."));
            } catch (error) {
                context=null; result.empty();
                status.text(__("Billing status unavailable. Verify permissions and scope, then reload."));
            } finally { setBusy(false); }
        };
        const render = () => {
            result.empty();
            if (!context) return;
            const batch=context.batch, correction=context.correction;
            const facts=$("<dl class='mb-3'></dl>").appendTo(result);
            fact(facts,"Issuing Company",context.issuing);
            fact(facts,"Requesting Company",context.requesting);
            fact(facts,"Billing month",context.month);
            fact(facts,"Batch",batch?.name || __("Not prepared"));
            if (batch) {
                fact(facts,"Status",batch.status);
                fact(facts,"Prepared by",batch.owner);
                fact(facts,"Approved by",batch.approved_by);
                fact(facts,"Material issue lines",batch.line_count);
                fact(facts,"Billing amount",ccpcBillingMoney(batch.total_cents));
                fact(facts,"Sales Invoice",batch.sales_invoice);
                fact(facts,"Purchase Invoice",batch.purchase_invoice);
            }
            if (correction) {
                $("<h5></h5>").text(__("Billing correction")).appendTo(result);
                const details=$("<dl></dl>").appendTo(result);
                fact(details,"Request",correction.name);
                fact(details,"Status",correction.status);
                fact(details,"Reason",correction.reason);
                fact(details,"Correction amount",ccpcBillingMoney(correction.amount_cents));
                fact(details,"Requested by",correction.requested_by);
                fact(details,"Approved by",correction.approved_by);
                fact(details,"Posted by",correction.posted_by);
                fact(details,"Credit Note",correction.credit_note);
                fact(details,"Debit Note",correction.debit_note);
            }
            const actions=ccpcBillingActions(context,role.val(),user);
            if (!actions.length) $("<p class='text-muted'></p>").text(__("No available action for this role and state.")).appendTo(result);
            actions.forEach(action => {
                const section=$("<div class='mb-3'></div>").appendTo(result);
                let reason=null, date=null;
                if (action==="request_correction") {
                    $("<label for='ccpc-billing-reason'></label>").text(__("Reason (8–500 characters)")).appendTo(section);
                    reason=$("<textarea id='ccpc-billing-reason' class='form-control mb-2' maxlength='500' rows='3'></textarea>").appendTo(section);
                }
                if (action==="create_correction_drafts") {
                    $("<label for='ccpc-billing-post-date'></label>").text(__("Correction posting date")).appendTo(section);
                    date=$("<input id='ccpc-billing-post-date' type='date' class='form-control mb-2'>").val(frappe.datetime.get_today()).appendTo(section);
                }
                $("<button type='button' class='btn btn-primary'></button>").text(__(labels[action])).appendTo(section).on("click",async () => {
                    if (busy || !context || !ccpcBillingActions(context,role.val(),user).includes(action)) return;
                    const selected=scope(), expected=epoch;
                    let args={name: action.includes("correction") && action!=="request_correction" ? correction?.name : batch?.name};
                    if (action==="prepare_batch") args={issuing:selected.issuing,requesting:selected.requesting,month:selected.month};
                    if (reason) {
                        args.reason=reason.val().trim();
                        if (args.reason.length<8 || args.reason.length>500) return frappe.msgprint(__("Enter a reason of 8–500 characters."));
                        // Server unique batch/request constraints are the final replay protection.
                        if (!window.crypto?.getRandomValues) return frappe.msgprint(__("Secure random request identifiers are unavailable in this browser."));
                        args.request_id=ccpcBillingRequestId(window.crypto);
                    }
                    if (date) {
                        args.posting_date=date.val();
                        if (!args.posting_date) return frappe.msgprint(__("Select the correction posting date."));
                    }
                    setBusy(true);
                    try {
                        if (!await ask(confirmations[action]) || expected!==epoch) return;
                        await call(action,args);
                        await refresh();
                    } catch (error) {
                        invalidate();
                        status.text(__("Action not confirmed. Reload billing status before retrying. Never assume a failed response means nothing was posted."));
                    } finally { setBusy(false); }
                });
            });
        };
        load.on("click",()=>{ if (!busy) refresh(); });
        // Re-entering Desk page must not expose stale actions.
        $(wrapper).on("show",()=>{ if (!busy) invalidate(); });
    };
}
if (typeof module !== "undefined") module.exports={ccpcBillingActions,ccpcBillingMoney,ccpcBillingRequestId};

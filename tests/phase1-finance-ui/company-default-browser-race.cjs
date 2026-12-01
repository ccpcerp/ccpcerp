// Real browser transport to a loopback-only Frappe WSGI server. No route mocks.
const { chromium } = require('@playwright/test');
const fs = require('node:fs');
(async () => {
  const c = JSON.parse(fs.readFileSync(0, 'utf8'));
  if (!/^http:\/\/127\.0\.0\.1:[0-9]+$/.test(c.origin) ||
      c.site !== 'ci-company-default-browser.localhost') throw Error('unsafe origin');
  const browser = await chromium.launch({headless: true});
  try {
    const ctx = await browser.newContext({extraHTTPHeaders: {'X-Frappe-Site-Name': c.site}});
    await ctx.addCookies([{name: 'sid', value: c.sid, url: c.origin, httpOnly: true}]);
    const page = await ctx.newPage();
    await page.goto(c.origin + '/api/method/ping');
    const result = await page.evaluate(async ({token, slip, issuer}) => {
      const headers = {'Accept': 'application/json', 'X-Frappe-CSRF-Token': token};
      const who = await fetch('/api/method/frappe.auth.get_logged_user', {headers});
      const actor_ok = who.ok && (await who.json()).message === issuer;
      if (!actor_ok) throw Error('wrong session actor');
      async function post() {
        const r = await fetch('/api/method/ccpcerp.ccpc_erp.withdrawal_slip_stock.issue_withdrawal_slip', {
          method:'POST', headers: {...headers, 'Content-Type':'application/json'},
          body: JSON.stringify({withdrawal_slip:slip})
        });
        const body = await r.json();
        const policy = body.exc_type === 'ValidationError' &&
          /changed during issuance|Stockroom Review|Fully Issued|already has a submitted/i.test(
            String(body._server_messages || '') + ' ' + String(body.exception || ''));
        return {status:r.status, type:body.exc_type || '', policy,
          submitted:body.message?.submitted, name:body.message?.name};
      }
      return {actor_ok, result: await post()};
    }, {token:c.token, slip:c.slip, issuer:c.issuer});
    process.stdout.write(JSON.stringify(result));
  } finally { await browser.close(); }
})().catch(() => { process.stderr.write('Browser regression failed (details suppressed)\n'); process.exitCode=1; });

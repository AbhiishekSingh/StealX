// Buyer side, end to end in a real browser: Purchase manager (98000 00004) and Buyer owner (98000 00003) of Patel Structural Works.
const { chromium } = require('playwright');
const BASE = 'http://127.0.0.1:5173';
let lastToast = ''; const results = []; const check = (n, ok, x = '') => results.push(`${ok ? 'PASS' : 'FAIL'}  ${n} ${ok ? '' : (x || 'toast: ' + lastToast)}`);
async function login(b, phone) {
  const c = await b.newContext({ viewport: { width: 1440, height: 900 } }); const p = await c.newPage();
  p.errs = []; p.on('pageerror', e => p.errs.push(e.message)); cur = p;
  await p.goto(BASE + '/login'); await p.fill('#phone', phone); await p.click('button[type=submit]');
  await p.waitForSelector('.testmode strong'); const code = await p.textContent('.testmode strong');
  for (const [i, d] of [...code].entries()) await p.locator('.otp input').nth(i).type(d);
  return p;
}
const toastText = async (p) => { await p.waitForSelector('.toast', { timeout: 8000 }); const t = await p.textContent('.toast'); lastToast = t; await p.$$eval('.toast button', bs => bs.forEach(b => b.click())); await p.waitForTimeout(200); return t; };
let cur = null; const step = async (name, fn) => { try { await fn(); } catch (e) { check(name, false, e.message.split('\n')[0]); if (cur) await cur.screenshot({ path: `shots/fail-${name.replace(/\W+/g, '-')}.png` }).catch(() => 0); } };
(async () => {
  const b = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium' });

  // ================= Purchase manager
  let p = await login(b, '9800000004');
  await step('PM lands on the buyer home', async () => {
    await p.waitForURL('**/buyer'); await p.waitForSelector('.kpi');
    check('PM lands on the buyer home', true);
    const nav = await p.$$eval('.side .nav-label', e => e.map(x => x.textContent));
    check('PM menu: Find steel and Enquiries, no Team', nav.includes('Find steel') && nav.includes('Enquiries & quotes') && !nav.includes('Team'), JSON.stringify(nav));
    await p.screenshot({ path: 'shots/b-pm-home.png' });
  });
  await step('Find steel', async () => {
    await p.goto(BASE + '/buyer/find'); await p.waitForSelector('tbody tr');
    const hidden = await p.$$('.price-hidden');
    check('Find: hidden prices say "Price on request"', hidden.length > 0);
    await p.screenshot({ path: 'shots/b-find.png' });
    await p.locator('tbody tr:has(button:has-text("Buy"))').first().locator('button:has-text("Buy")').click();
    await p.waitForSelector('.drawer .breakup');
    const total = await p.textContent('.drawer .breakup .total b');
    check('Buy drawer shows a live price breakup with GST', total.startsWith('₹'));
    await p.locator('.drawer input[type=number]').fill('5');
    await p.screenshot({ path: 'shots/b-buy.png' });
    await p.click('.drawer-foot button:has-text("Buy at")');
    check('PM buys at the shown price; owner approval needed', (await toastText(p)).includes('Buyer owner needs to approve'));
    await p.click('text=Stockists for a product');
    await p.selectOption('.filter-bar select', { label: 'ISMB 200 Beam' });
    await p.waitForSelector('text=Available now');
    check('Search stockists by product shows who has it now', (await p.$$('tbody tr')).length > 0);
  });
  await step('New enquiry', async () => {
    await p.goto(BASE + '/buyer/enquiries/new'); await p.waitForSelector('.line-form');
    await p.locator('.line-form select').nth(1).selectOption({ label: 'MS Angle 50×50×5' });
    await p.fill('.spec-row .afield.qty input', '12000');
    await p.locator('.spec-row .afield.unit select').selectOption('KG');
    check('Cart converts kg to MT', (await p.textContent('.spec-row .ton')).includes('12 MT'));
    await p.click('.line-form button:has-text("Add to enquiry")');
    await p.click('text=Add item');
    await p.locator('.line-form select').nth(1).selectOption({ label: 'ISMB 200 Beam' });
    await p.fill('.spec-row .afield.qty input', '30');
    await p.locator('.line-form .grid2 select').first().selectOption('only');
    await p.locator('.line-form .brand-chips button:has-text("JSW")').click();
    await p.click('.line-form button:has-text("Add to enquiry")');
    await p.screenshot({ path: 'shots/b-cart.png', fullPage: true });
    await p.click('button:has-text("Save draft")');
    check('Draft saved', (await toastText(p)).includes('Draft saved'));
    await p.click('button:has-text("Review & send")'); await p.waitForSelector('.modal table');
    await p.click('.modal button:has-text("Send to stockists")');
    check('Enquiry sent with two items', (await toastText(p)).includes('2 items'));
    await p.waitForSelector('.item-row');
    check('Sent enquiry shows its items', (await p.$$('.item-row')).length === 2);
  });
  await step('Counter an offer', async () => {
    await p.goto(BASE + '/buyer/enquiries'); await p.waitForSelector('.item-row');
    await p.click('.enq-card:has-text("ENQ-5101") .item-row:has-text("ISMB 200")'); await p.waitForSelector('.quote');
    check('Quotes are compared side by side; lowest marked', !!(await p.$('.quote.best .badge:has-text("Lowest")')));
    check('Waiting thread has no actions', !(await p.$('.quote:has-text("Waiting for stockist") button:has-text("Counter")')));
    await p.screenshot({ path: 'shots/b-quotes.png', fullPage: true });
    await p.click('.quote:has-text("Deccan") button:has-text("Counter")');
    await p.fill('.modal input[type=number] >> nth=0', '61000');
    await p.click('.modal button:has-text("Send counter")');
    check('PM sends a counter', (await toastText(p)).includes('Counter sent'));
    await p.waitForSelector('.quote:has-text("Deccan") .badge:has-text("Waiting for stockist")');
    check('Thread now waits for the stockist', true);
  });
  await step('PM credit view', async () => {
    await p.goto(BASE + '/buyer/credit'); await p.waitForSelector('.kpi');
    check('PM sees the limit only, not documents', !!(await p.$('text=Your Buyer owner manages')) && !(await p.$('text=Documents the NBFC asked for')));
    await p.goto(BASE + '/buyer/orders'); await p.waitForSelector('tbody tr');
    await p.click('tbody tr:has-text("ORD-26-P201")'); await p.waitForSelector('.drawer .breakup');
    check('PM cannot reduce or cancel', !(await p.$('.drawer-foot button:has-text("Reduce")')) && !(await p.$('.drawer-foot button:has-text("cancel")')));
  });
  check('No page errors for the Purchase manager', p.errs.length === 0, p.errs.join('|'));

  // ================= Buyer owner
  p = await login(b, '9800000003');
  await step('Owner home', async () => {
    await p.waitForURL('**/buyer'); await p.waitForSelector('.todo-row');
    check('Owner home lists actions', (await p.$$('.todo-row')).length >= 2);
    await p.screenshot({ path: 'shots/b-owner-home.png' });
  });
  await step('Deal approvals', async () => {
    await p.goto(BASE + '/buyer/deals'); await p.waitForSelector('.deal-grid .card');
    await p.screenshot({ path: 'shots/b-deals.png', fullPage: true });
    await p.click('.card:has-text("DEAL-P001") button:has-text("Approve deal")');
    check('Owner approves a shown-price deal', (await toastText(p)).includes('stockist owner'));
    const pm = p.locator('.card:has(.badge:has-text("Your approval needed"))').filter({ hasText: '5 MT' }).first();
    await pm.locator('button:has-text("Reject")').click();
    await p.click('.reason-chips button >> nth=0');
    await p.click('.modal button:has-text("Reject deal")');
    check('Owner rejects the PM\'s deal; stock released', (await toastText(p)).includes('rejected'));
  });
  await step('Accept an offer', async () => {
    await p.goto(BASE + '/buyer/enquiries'); await p.waitForSelector('.item-row');
    await p.click('.enq-card:has-text("ENQ-5101") .item-row:has-text("Angle")'); await p.waitForSelector('.quote');
    await p.click('.quote:has-text("Gujarat") button:has-text("Accept")'); await p.waitForSelector('.modal .breakup');
    await p.waitForTimeout(500); await p.screenshot({ path: 'shots/b-accept.png' });
    await p.click('.modal button:has-text("Accept and create deal")');
    check('Owner accepts an offer: deal created and approved', (await toastText(p)).includes('Waiting for the stockist owner'));
  });
  await step('Orders', async () => {
    await p.goto(BASE + '/buyer/orders'); await p.waitForSelector('tbody tr');
    await p.screenshot({ path: 'shots/b-orders.png' });
    await p.click('tbody tr:has-text("ORD-26-P201")'); await p.waitForSelector('text=Reduce quantity');
    await p.click('text=Reduce quantity'); await p.fill('.modal input', '20'); await p.click('.modal button:has-text("Reduce")');
    check('Owner reduces a held order', (await toastText(p)).includes('Reduced to 20 MT'));
    await p.click('.drawer-head button[aria-label=Close]');
    await p.click('tbody tr:has-text("ORD-26-P202")'); await p.waitForSelector('text=Goods received');
    check('Dispatch files are linked', !!(await p.$('.drawer a:has-text("weighbridge.pdf")')));
    await p.screenshot({ path: 'shots/b-order-drawer.png' });
    await p.click('.drawer-foot button:has-text("Goods received")'); await p.click('.modal button:has-text("Goods received")');
    check('Owner confirms receipt', (await toastText(p)).includes('Marked received'));
    await p.waitForSelector('.drawer-foot button:has-text("Accept delivery")');
    await p.click('.drawer-foot button:has-text("Accept delivery")'); await p.click('.modal button:has-text("Accept delivery")');
    check('Owner accepts the delivery', (await toastText(p)).includes('Delivery accepted'));
    await p.click('.drawer-head button[aria-label=Close]');
    await p.click('tbody tr:has-text("ORD-26-P203")'); await p.waitForSelector('.drawer-foot button:has-text("Raise a dispute")');
    await p.click('.drawer-foot button:has-text("Raise a dispute")'); await p.waitForSelector('text=What\'s wrong');
    const dz = p.locator('.drawer').last();
    await dz.locator(".choice:has-text(\"Damaged goods\")").click();
    await dz.locator('textarea').fill('Six angles bent at the edges during unloading.');
    await dz.locator('input[type=file]').setInputFiles('/tmp/load.png');
    await dz.locator('button:has-text("Raise dispute")').click();
    check('Owner raises a dispute with evidence', (await toastText(p)).includes('raised'));
  });
  await step('Disputes', async () => {
    await p.goto(BASE + '/buyer/disputes'); await p.waitForSelector('tbody tr');
    await p.click('tbody tr >> nth=0'); await p.waitForSelector('.thread .msg');
    check('Dispute thread shows our message and evidence', !!(await p.$('.thread .msg:has-text("load.png")')));
  });
  await step('Credit', async () => {
    await p.goto(BASE + '/buyer/credit'); await p.waitForSelector('.doc-row');
    await p.screenshot({ path: 'shots/b-credit.png', fullPage: true });
    await p.locator('.doc-row:has-text("Income-tax") input[type=file]').setInputFiles('/tmp/wb.pdf');
    check('Owner re-uploads a document the NBFC asked for', (await toastText(p)).includes('uploaded'));
    await p.click('.toggle-row button[role=switch], .toggle-row .toggle');
    await p.click('.modal button:has-text("Stop sharing")');
    check('Owner withdraws NBFC consent', (await toastText(p)).includes('withdrawn'));
  });
  await step('Team', async () => {
    await p.goto(BASE + '/buyer/team'); await p.waitForSelector('tbody tr');
    await p.click('text=Add Purchase manager');
    await p.fill('.drawer input >> nth=0', 'Neha Shah'); await p.fill('.drawer input >> nth=1', '9811122233');
    await p.click('.drawer-foot button:has-text("Add")');
    check('Owner adds a Purchase manager', (await toastText(p)).includes('added'));
  });
  await step('Light mode', async () => {
    await p.goto(BASE + '/settings'); await p.waitForTimeout(600);
    const light = await p.$('.appearance-opt:has-text("Light")');
    if (light) {
      await light.click(); await p.waitForTimeout(500);
      await p.goto(BASE + '/buyer/find'); await p.waitForSelector('tbody tr'); await p.waitForTimeout(400);
      await p.screenshot({ path: 'shots/b-find-light.png' });
      await p.goto(BASE + '/settings'); await p.click('.appearance-opt:has-text("Dark")'); await p.waitForTimeout(400);
    }
  });
  check('No page errors for the Buyer owner', p.errs.length === 0, p.errs.join('|'));

  // ================= others
  p = await login(b, '9800000005'); await p.waitForURL('**/home');
  await p.goto(BASE + '/buyer/find'); await p.waitForTimeout(1200);
  check('Unverified buyer sees the not-verified notice', !!(await p.$('text=isn\'t verified yet')));
  p = await login(b, '9800000001'); await p.waitForURL('**/stockist');
  await p.goto(BASE + '/buyer'); await p.waitForTimeout(800);
  check('Stockist is sent away from the buyer area', !p.url().includes('/buyer'));

  console.log(results.join('\n')); console.log(`${results.filter(r => r.startsWith('PASS')).length}/${results.length} passed`);
  await b.close();
})();

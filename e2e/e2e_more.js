// Gap-review build, end to end: enquiry cart v1.8 (specs, pieces, review), history, post to all, company profile,
// documents, support tickets (company + admin, profile change), my activity, self sign-up and status page,
// stock movements, item master template editor, job schedule in System health.
const { chromium } = require('playwright');
const BASE = 'http://127.0.0.1:5173';
let lastToast = ''; const results = []; const check = (n, ok, x = '') => results.push(`${ok ? 'PASS' : 'FAIL'}  ${n} ${ok ? '' : (x || 'toast: ' + lastToast)}`);
let cur = null;
async function login(b, phone) {
  const c = await b.newContext({ viewport: { width: 1440, height: 900 } }); const p = await c.newPage();
  p.errs = []; p.on('pageerror', e => p.errs.push(e.message)); cur = p;
  await p.goto(BASE + '/login'); await p.fill('#phone', phone); await p.click('button[type=submit]');
  await p.waitForSelector('.testmode strong'); const code = await p.textContent('.testmode strong');
  for (const [i, d] of [...code].entries()) await p.locator('.otp input').nth(i).type(d);
  return p;
}
async function staff(b, email) {
  require('child_process').execSync(`psql -h /tmp/pg -U postgres -d steelx -c "update mfa_factors set last_used_step=null" -q`);
  const c = await b.newContext({ viewport: { width: 1440, height: 900 } }); const p = await c.newPage();
  p.errs = []; p.on('pageerror', e => p.errs.push(e.message)); cur = p;
  await p.goto(BASE + '/admin/login');
  await p.fill('#email', email); await p.fill('#password', 'SteelX@Demo2026'); await p.click('button[type=submit]');
  await p.waitForSelector('.otp'); await p.click('text=Fill the current code'); await p.waitForURL('**/admin'); return p;
}
const toastText = async (p) => { await p.waitForSelector('.toast', { timeout: 8000 }); const t = await p.textContent('.toast'); lastToast = t; await p.$$eval('.toast button', bs => bs.forEach(b => b.click())); await p.waitForTimeout(200); return t; };
const step = async (name, fn) => { try { await fn(); } catch (e) { check(name, false, e.message.split('\n')[0]); if (cur) await cur.screenshot({ path: `shots/fail-${name.replace(/\W+/g, '-')}.png` }).catch(() => 0); } };

(async () => {
  const b = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium' });

  // ================= Purchase manager: v1.8 cart with specification, pieces, review; post to all; history
  let p = await login(b, '9800000004'); await p.waitForURL('**/buyer');
  const pmPage = p;
  await step('Cart with pieces', async () => {
    await p.goto(BASE + '/buyer/enquiries/new'); await p.waitForSelector('.line-form');
    await p.locator('.line-form select').nth(0).selectOption({ label: 'TMT bar' });
    await p.locator('.line-form select').nth(1).selectOption({ label: 'TMT Bar 12 mm Fe 550D' });
    await p.locator('.line-form select').nth(2).selectOption('Fe 550D');
    await p.locator('.spec-row select').first().selectOption('12');
    await p.fill('.spec-row .afield.qty input', '500');
    await p.locator('.spec-row .afield.unit select').selectOption('PCS');
    await p.waitForSelector('.spec-row .ton:has-text("MT")');
    check('Pieces convert to tonnes as you type', (await p.textContent('.spec-row .ton')).includes('5.334'));
    await p.fill('.line-form input[placeholder^="Cut lengths"]', 'Test certificate needed');
    await p.click('button:has-text("Add & next of same item")');
    await p.waitForSelector('.cart-row');
    check('Add & next keeps the item and unit, clears the sizes', (await p.locator('.spec-row .afield.unit select').inputValue()) === 'PCS');
    await p.locator('.spec-row select').first().selectOption('6');
    await p.fill('.spec-row .afield.qty input', '80');
    await p.click('.line-form button:has-text("Add to enquiry")');
    check('Two compact rows in the cart', (await p.$$('.cart-row')).length === 2);
    check('Sticky bar totals the tonnes', (await p.textContent('.cart-bar')).includes('5.761 MT'));
    await p.click('.cart-row >> nth=1 >> button[title^="Copy"]');
    await p.locator('.line-form select').nth(0).selectOption({ label: 'Plate' });
    await p.locator('.line-form select').nth(1).selectOption({ label: 'MS Plate 10 mm E250' });
    await p.fill('.spec-row .afield.qty input', '4'); await p.locator('.spec-row .afield.unit select').selectOption('PCS');
    check('Plate in pieces needs sizes: weight pending', !!(await p.$('.spec-row .badge:has-text("Weight pending")')));
    await p.locator('.spec-row input').nth(0).fill('2000'); await p.locator('.spec-row input').nth(1).fill('6300');
    await p.click('.line-form button:has-text("Add to enquiry")');
    await p.screenshot({ path: 'shots/m-cart.png', fullPage: true });
    await p.click('button:has-text("Review & send")'); await p.waitForSelector('.modal table');
    check('Review lists every line with tonnes', (await p.$$('.modal tbody tr')).length === 3);
    await p.waitForTimeout(400); await p.screenshot({ path: 'shots/m-review.png' });
    await p.click('.modal button:has-text("Send to stockists")');
    check('Enquiry with pieces sent', (await toastText(p)).includes('3 items'));
    await p.waitForSelector('.timeline li');
    check('Enquiry history shows the send', (await p.textContent('.timeline')).includes('Sent to stockists'));
  });
  await step('Post to all from Find', async () => {
    await p.goto(BASE + '/buyer/find'); await p.waitForSelector('tbody tr');
    await p.locator('tbody tr').first().locator('button:has-text("Post to all")').click();
    await p.waitForURL('**/enquiries/new?item=*'); await p.waitForSelector('.line-form');
    check('Post to all opens the cart with the item', (await p.locator('.line-form select').nth(1).inputValue()) !== '');
  });
  await step('History of a negotiated enquiry', async () => {
    await p.goto(BASE + '/buyer/enquiries'); await p.waitForSelector('.enq-card');
    await p.click('.enq-card:has-text("ENQ-5101") h3 a'); await p.waitForSelector('.timeline li');
    check('History shows stockist quotes', (await p.textContent('.timeline')).includes('Deccan Metals: Quoted'));
    await p.screenshot({ path: 'shots/m-history.png', fullPage: true });
  });
  await step('PM profile, activity, support', async () => {
    await p.goto(BASE + '/buyer/profile'); await p.waitForSelector('.doc-row');
    check('PM sees the profile but no upload buttons', !(await p.$('.doc-row button:has-text("Upload")')));
    await p.goto(BASE + '/buyer/activity'); await p.waitForSelector('tbody tr');
    check('My activity lists my actions', (await p.textContent('tbody')).includes('Sent an enquiry'));
    await p.goto(BASE + '/buyer/support'); await p.click('button:has-text("New ticket")');
    await p.fill('.drawer input.ainput', 'Quote page slow'); await p.fill('.drawer textarea', 'The quotes page takes long to open.');
    await p.click('.drawer-foot button:has-text("Send")');
    check('PM raises a support ticket', (await toastText(p)).includes('sent to Steel Exchange support'));
  });
  check('No page errors for the Purchase manager', p.errs.length === 0, p.errs.join('|'));

  // ================= Buyer owner: profile change request, document upload
  p = await login(b, '9800000003'); await p.waitForURL('**/buyer');
  await step('Owner profile', async () => {
    await p.goto(BASE + '/buyer/profile'); await p.waitForSelector('.doc-row');
    await p.screenshot({ path: 'shots/m-profile.png', fullPage: true });
    await p.locator('.doc-row:has-text("Bank statement or cancelled cheque") input[type=file]').setInputFiles('/tmp/wb.pdf');
    check('Owner uploads a company document', (await toastText(p)).includes('will verify'));
    await p.click('button:has-text("Ask to change details")'); await p.waitForSelector('.drawer .brand-chips');
    await p.click('.drawer .brand-chips button:has-text("MS Flat 50×6")');
    await p.fill('.drawer input[type=number]', '12');
    await p.fill('.drawer textarea', 'We now also buy flats; minimum order 12 MT.');
    await p.click('.drawer-foot button:has-text("Send")');
    check('Owner asks to change items and minimum order', (await toastText(p)).includes('sent to Steel Exchange support'));
    await p.waitForSelector('text=is with Steel Exchange support');
  });
  check('No page errors for the Buyer owner', p.errs.length === 0, p.errs.join('|'));

  // ================= Admin: support tickets, apply change, item master editor, job schedule
  p = await staff(b, 'admin@steelx.dev');
  await step('Admin support', async () => {
    await p.goto(BASE + '/admin/support'); await p.waitForSelector('tbody tr');
    check('Admin sees open tickets', (await p.$$('tbody tr')).length >= 2);
    await p.click('tbody tr:has-text("Change our company details")'); await p.waitForSelector('.change-box');
    await p.screenshot({ path: 'shots/m-admin-ticket.png' });
    await p.click('.change-box button:has-text("Apply change")'); await p.click('.reason-chips button >> nth=0'); await p.click('.modal button:has-text("Apply change")');
    check('Admin applies the profile change', (await toastText(p)).includes('Change applied'));
    await p.click('.drawer-head button[aria-label=Close]');
    await p.click('text=Needs reply'); await p.click('tbody tr:has-text("Quote page slow")');
    await p.fill('.drawer textarea', 'We have sped it up. Please try again.'); await p.click('.drawer-foot button:has-text("Send reply")');
    check('Admin replies to a ticket', (await toastText(p)).includes('Reply sent'));
  });
  await step('Item master editor', async () => {
    await p.goto(BASE + '/admin/masters'); await p.waitForSelector('tbody tr');
    await p.click('tbody tr:has-text("MS Plate 10 mm") button:has-text("Edit")'); await p.waitForSelector('.item-spec');
    await p.locator('.spec-preview-row input').nth(0).fill('1500'); await p.locator('.spec-preview-row input').nth(1).fill('6000');
    await p.waitForTimeout(200);
    check('Template preview converts pieces', (await p.textContent('.spec-ton')).includes('MT'));
    await p.screenshot({ path: 'shots/m-item-spec.png' });
    await p.click('.modal button:has-text("Cancel")');
  });
  await step('Job schedule shown', async () => {
    await p.goto(BASE + '/admin/health'); await p.waitForSelector('text=every 15 min');
    check('System health shows each job schedule', !!(await p.$('text=daily at 06:30')));
  });
  check('No page errors for the admin', p.errs.length === 0, p.errs.join('|'));

  // ================= Stockist: movements, profile, support reply visible to PM
  p = await login(b, '9800000001'); await p.waitForURL('**/stockist');
  await step('Stock movements', async () => {
    await p.goto(BASE + '/stockist/stock'); await p.waitForSelector('.stock-table tbody tr');
    await p.locator('.stock-table tbody tr').first().locator('button:has-text("Movements")').click();
    await p.waitForSelector('.drawer tbody tr');
    check('Stock movements drawer lists changes', (await p.$$('.drawer tbody tr')).length >= 1);
    await p.click('.drawer-head button[aria-label=Close]');
    await p.goto(BASE + '/stockist/profile'); await p.waitForSelector('.doc-row');
    check('Stockist profile lists warehouses', (await p.textContent('.apage')).includes('Warehouses'));
  });
  check('No page errors for the stockist', p.errs.length === 0, p.errs.join('|'));

  p = pmPage; cur = p; await p.goto(BASE + '/buyer');
  await step('PM sees the reply', async () => {
    await p.click('button[aria-label^="Notifications"]'); await p.waitForSelector('.inbox-item');
    await p.click('.inbox-item:has-text("Steel Exchange replied")'); await p.waitForSelector('.drawer .thread .msg.admin');
    check('Notification opens the ticket with the reply', (await p.textContent('.drawer .thread')).includes('sped it up'));
  });

  // ================= Self sign-up and status page
  const c = await b.newContext({ viewport: { width: 1440, height: 900 } }); p = await c.newPage(); p.errs = []; p.on('pageerror', e => p.errs.push(e.message)); cur = p;
  await step('Self sign-up', async () => {
    await p.goto(BASE + '/login'); await p.click('text=Register your company');
    await p.fill('#phone', '9876512345'); await p.click('button[type=submit]');
    await p.waitForSelector('.testmode strong'); const code = await p.textContent('.testmode strong');
    for (const [i, d] of [...code].entries()) await p.locator('.otp input').nth(i).type(d);
    await p.waitForSelector('.signup-steps');
    await p.click('.type-pick button:has-text("Stockist")');
    await p.locator('.signup select').first().selectOption({ index: 1 });
    await p.fill('.signup .grid2 .afield:nth-child(2) input', 'Sabarmati Steel Traders');
    await p.fill('.signup input.mono', '24AAKCS5678M1Z5'); await p.click('button:has-text("Fetch details")');
    await p.waitForSelector('.gst-box');
    await p.screenshot({ path: 'shots/m-signup-1.png' });
    await p.click('button:has-text("Next: Addresses")'); await p.waitForSelector('.place-row');
    await p.click('button:has-text("Next: Items")');
    await p.click('.brand-chips button:has-text("TMT Bar 12 mm")'); await p.click('.brand-chips button:has-text("MS Angle")');
    await p.fill('.signup input[type=number]', '5');
    await p.click('button:has-text("Next: Owner")');
    await p.fill('.signup .grid3 input >> nth=0', 'Harsh Mehta'); await p.fill('.signup input[maxlength="6"]', '380001');
    await p.check('.toggle-row input[type=checkbox]');
    await p.screenshot({ path: 'shots/m-signup-4.png', fullPage: true });
    await p.click('button:has-text("Submit for verification")');
    await p.waitForURL('**/home'); await p.waitForSelector('.signup-status');
    check('Sign-up lands on the status page', (await p.textContent('.pending')).includes('Upload your documents'));
    await p.locator('.doc-row:has-text("PAN card") input[type=file]').setInputFiles('/tmp/wb.pdf');
    check('Pending company uploads a document', (await toastText(p)).includes('will verify'));
    await p.screenshot({ path: 'shots/m-status.png', fullPage: true });
  });
  check('No page errors in sign-up', p.errs.length === 0, p.errs.join('|'));

  console.log(results.join('\n')); console.log(`${results.filter(r => r.startsWith('PASS')).length}/${results.length} passed`);
  await b.close();
})();

const { chromium } = require('playwright');
const { execSync } = require('child_process');
const BASE = 'http://127.0.0.1:5173';
const results = []; const check = (n, ok, x='') => results.push(`${ok?'PASS':'FAIL'}  ${n} ${x}`);
async function login(b, email, portal) {
  execSync(`psql -h /tmp/pg -U postgres -d steelx -c "update mfa_factors set last_used_step=null" -q`);
  const c = await b.newContext({ viewport: { width: 1440, height: 900 } }); const p = await c.newPage();
  p.errors = []; p.on('pageerror', e => p.errors.push(e.message)); p.on('console', m => { if (m.type()==='error' && !/Failed to load resource/.test(m.text())) p.errors.push(m.text()); });
  await p.goto(BASE + '/admin/login');
  if (portal === 'verification_officer') await p.click('text=Verification officer');
  await p.fill('#email', email); await p.fill('#password', 'SteelX@Demo2026'); await p.click('button[type=submit]');
  await p.waitForSelector('.otp'); await p.click('text=Fill the current code'); await p.waitForURL('**/admin'); await p.waitForSelector('.q-row');
  return p;
}
(async () => {
  const b = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium' });
  const p = await login(b, 'admin@steelx.dev', 'super_admin');
  check('Super admin lands on admin dashboard', true);
  check('Dashboard: work queue ranked, most overdue first', await p.$eval('.q-row', r => r.classList.contains('overdue')));
  check('Dashboard: funnel, money at risk, rates and health shown',
    (await p.$$eval('.card-head h3', h => h.map(x => x.textContent))).join('|').includes('Trade funnel') && !!(await p.$('.money-row')) && !!(await p.$('.rates-full')) && !!(await p.$('.health-strip')));
  await p.click('.dash-ctl button:has-text("7 days")'); await p.waitForTimeout(1200);
  check('Dashboard: 7-day period compares with the previous 7 days', (await p.textContent('.kpis6')).includes('previous 7 days'));
  await p.click('.dash-ctl button:has-text("Today")'); await p.waitForTimeout(800);
  // Appearance: switch to light in Settings, survives reload, then back to dark
  await p.goto(BASE + '/admin/settings'); await p.waitForSelector('.appearance-opt');
  await p.click('.appearance-opt:has-text("Light")'); await p.waitForTimeout(800); await p.reload(); await p.waitForTimeout(1200);
  check('Settings: light mode applies and is remembered', await p.evaluate(() => document.documentElement.dataset.theme) === 'light');
  await p.click('.appearance-opt:has-text("Dark")'); await p.waitForTimeout(800);
  check('Settings: back to dark', await p.evaluate(() => document.documentElement.dataset.theme) === 'dark');
  await p.waitForTimeout(500); await p.screenshot({ path: 'shots/a-dashboard.png', fullPage: true });
  const pages = [['signups','Sign-up approvals'],['documents','Document verification'],['orgs','Companies'],['users','Users'],['stock','Stock & price history'],
    ['products','Product approvals'],['requirements','Requirements'],['deals','Deals & escalation'],['orders','Orders & payments'],['disputes','Disputes'],
    ['commission','Commission'],['team','Admin team'],['access','Roles & access'],['settings','Settings'],['masters','Masters'],['reports','Reports'],
    ['audit','Audit & security'],['notifications','Notifications'],['view-as','View as user'],['privacy','Privacy & retention'],['health','System health']];
  for (const [path, title] of pages) {
    await p.goto(BASE + '/admin/' + path); await p.waitForSelector('h1'); await p.waitForTimeout(900);
    const h = await p.textContent('h1'); const errs = await p.$$eval('.error', e => e.map(x => x.textContent));
    check(`Page /admin/${path}`, h.includes(title) && errs.length === 0, errs.join('|'));
    if (['signups','access','stock','commission','team','orgs','deals','reports'].includes(path)) await p.screenshot({ path: `shots/a-${path}.png` });
  }
  // sign-up drawer with checks
  await p.goto(BASE + '/admin/signups'); await p.waitForSelector('tbody tr'); await p.click('tbody tr'); await p.waitForSelector('.check');
  check('Sign-up drawer shows automatic checks', (await p.$$('.check')).length === 7);
  await p.screenshot({ path: 'shots/a-signup-drawer.png' });
  // document preview + approve
  await p.goto(BASE + '/admin/documents'); await p.waitForSelector('tbody tr'); await p.click('tbody tr'); await p.waitForSelector('.doc-frame');
  await p.waitForTimeout(800); await p.screenshot({ path: 'shots/a-document.png' });
  await p.click('.actionbar >> text=Approve'); await p.waitForSelector('.toast');
  check('Document approved from drawer', (await p.textContent('.toast')).includes('approved'));
  // company page tabs
  await p.goto(BASE + '/admin/orgs'); await p.fill('input[aria-label=Search]', 'Mahalaxmi'); await p.click('tbody tr:has-text("Mahalaxmi")'); await p.waitForSelector('.atabs');
  for (const t of ['Warehouses & team','Current stock','Past products & prices','Requirements & requests','Negotiations','Deals & orders','Activity']) {
    await p.getByRole('tab', { name: t, exact: true }).click(); await p.waitForTimeout(700);
    const errs = await p.$$eval('.error', e => e.length); check(`Company tab: ${t}`, errs === 0);
  }
  await p.getByRole('tab', { name: 'Past products & prices' }).click(); await p.waitForTimeout(800); await p.screenshot({ path: 'shots/a-company-prices.png' });
  // matrix money change -> pending
  await p.goto(BASE + '/admin/access'); await p.waitForSelector('.matrix select');
  await p.selectOption('select[aria-label="Approve final deal for Purchase manager"]', 'yes');
  await p.fill('#rs-txt', 'Owner travelling for two weeks'); await p.click('text=Send for approval'); await p.waitForSelector('.toast');
  await p.waitForTimeout(600); check('Money right change goes to second approval', (await p.$$eval('.toast', t => t.map(x => x.textContent).join(' '))).toLowerCase().includes('second super admin'));
  // stock board expand + history chart
  await p.goto(BASE + '/admin/stock'); await p.waitForSelector('.board-row[role=button]'); await p.click('.board-row[role=button]'); await p.waitForTimeout(500);
  await p.screenshot({ path: 'shots/a-stock-board.png' });
  await p.click('.atabs >> text=Price history'); await p.waitForSelector('svg[role=img]'); await p.waitForTimeout(500);
  await p.mouse.move(700, 450); await p.waitForTimeout(300); await p.screenshot({ path: 'shots/a-price-history.png' });
  check('Price history chart renders', true);
  // view as user (new tab)
  await p.goto(BASE + '/admin/view-as?'); await p.waitForSelector('select');
  await p.fill('input[placeholder="Name or mobile"]', 'Kavita'); await p.waitForTimeout(700);
  const opt = await p.$eval('select', s => [...s.options].find(o => o.text.includes('Kavita')).value);
  await p.selectOption('select', opt); await p.fill('text=Reason (e.g. ticket number) >> xpath=.. >> input', 'Ticket 301 credit limit');
  const [tab] = await Promise.all([p.context().waitForEvent('page'), p.click('text=Start support view')]);
  await tab.waitForSelector('.support-banner'); await tab.waitForTimeout(800);
  check('Support view opens read-only with banner', (await tab.textContent('.support-banner')).includes('Kavita Shah'));
  await tab.screenshot({ path: 'shots/a-support-view.png' });
  // officer limits
  const o = await login(b, 'officer@steelx.dev', 'verification_officer');
  const nav = await o.$$eval('.side a.nav .nav-label', a => a.map(x => x.textContent));
  check('Officer sidebar limited to own modules', nav.includes('Sign-up approvals') && !nav.includes('Roles & access') && !nav.includes('Commission'), JSON.stringify(nav));
  // second admin approves
  const s2 = await login(b, 'admin2@steelx.dev', 'super_admin');
  await s2.goto(BASE + '/admin/access?tab=pending'); await s2.waitForSelector('tbody tr');
  await s2.getByRole('button', { name: 'Approve', exact: true }).first().click(); await s2.waitForSelector('.toast');
  check('Second Super admin approves money change', (await s2.textContent('.toast')).includes('Approved'));
  // mobile
  const m = await b.newPage({ viewport: { width: 390, height: 844 } });
  check('No JS errors (super admin session)', p.errors.length === 0, p.errors.slice(0,3).join(' | '));
  console.log(results.join('\n')); await b.close();
})().catch(e => { console.log(results.join('\n')); console.error('CRASH', e.message); process.exit(1); });

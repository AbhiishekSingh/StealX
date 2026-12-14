const { chromium } = require('playwright');
const BASE = 'http://127.0.0.1:5173';
const results = [];
const check = (name, ok, extra='') => { results.push(`${ok ? 'PASS' : 'FAIL'}  ${name} ${extra}`); };
(async () => {
  const b = await chromium.launch({ executablePath: '/opt/pw-browsers/chromium' });
  const errors = [];
  const newPage = async (w=1440,h=900) => { const c = await b.newContext({ viewport: { width: w, height: h } }); const p = await c.newPage(); p.on('pageerror', e => errors.push(e.message)); return p; };

  // 1. Stockist owner: OTP login → workspace with his sections
  let p = await newPage();
  await p.goto(BASE + '/login');
  await p.fill('#phone', '98000 00001'); await p.click('button[type=submit]');
  await p.waitForSelector('.testmode strong');
  const code = await p.textContent('.testmode strong');
  for (const [i, d] of [...code].entries()) await p.locator('.otp input').nth(i).type(d);
  await p.waitForURL('**/stockist');
  await p.waitForSelector('.side .nav-label');
  const mods = await p.$$eval('.side .nav-label', els => els.map(e => e.textContent));
  check('Stockist owner signs in with OTP (auto-submit on 6th digit) and lands in the stockist workspace', true);
  check('Owner sees permission-driven sections', mods.includes('Stock approvals') && mods.includes('Deal approvals') && mods.includes('Team'), JSON.stringify(mods));
  await p.waitForTimeout(400);
  await p.screenshot({ path: 'shots/home-stockist.png', fullPage: true });
  await p.reload(); await p.waitForSelector('.side .nav-label');
  check('Session survives page reload', p.url().endsWith('/stockist'));
  await p.click('button.me'); await p.click('text=Sign out'); await p.waitForURL('**/login');
  check('Sign out returns to company login', true);
  await p.goto(BASE + '/home'); await p.waitForURL('**/login');
  check('Workspace blocked after sign-out', true);

  // 2. Wrong OTP shows error
  p = await newPage();
  await p.goto(BASE + '/login');
  await p.fill('#phone', '9800000002'); await p.click('button[type=submit]');
  await p.waitForSelector('.otp');
  const real = await p.textContent('.testmode strong');
  const wrong = real === '111111' ? '222222' : '111111';
  for (const [i, d] of [...wrong].entries()) await p.locator('.otp input').nth(i).type(d);
  await p.waitForSelector('.error');
  check('Wrong OTP shows tries left', (await p.textContent('.error')).includes('4 tries left'), await p.textContent('.error'));
  await p.click('text=Use it'); await p.waitForURL('**/stockist');
  check('"Use it" test-mode button signs in', true);

  // 3. Pending company
  p = await newPage();
  await p.goto(BASE + '/login'); await p.fill('#phone', '9800000005'); await p.click('button[type=submit]');
  await p.click('text=Use it'); await p.waitForURL('**/home'); await p.waitForSelector('.pending');
  check('Pending company sees approval notice, no trading sections', (await p.$$('.module')).length === 0);
  await p.screenshot({ path: 'shots/home-pending.png' });

  // 4. Suspended company
  p = await newPage();
  await p.goto(BASE + '/login'); await p.fill('#phone', '9800000006'); await p.click('button[type=submit]');
  await p.click('text=Use it'); await p.waitForSelector('.error');
  check('Suspended company is refused with a clear message', (await p.textContent('.error')).includes('suspended'));

  // 5. Super admin
  p = await newPage();
  await p.goto(BASE + '/admin/login');
  await p.fill('#email', 'admin@steelx.dev'); await p.fill('#password', 'SteelX@Demo2026');
  await p.click('button[type=submit]'); await p.waitForSelector('.otp');
  await p.screenshot({ path: 'shots/admin-mfa.png' });
  await p.click('text=Fill the current code'); await p.waitForURL('**/admin'); await p.waitForSelector('.side a.nav');
  const amods = await p.$$eval('.side a.nav .nav-label', els => els.map(e => e.textContent));
  check('Super admin signs in with password + authenticator', amods.includes('Roles & access'), JSON.stringify(amods));
  await p.screenshot({ path: 'shots/home-admin.png', fullPage: true });

  // 6. Officer trying Super admin portal
  p = await newPage();
  await p.goto(BASE + '/admin/login');
  await p.fill('#email', 'officer@steelx.dev'); await p.fill('#password', 'SteelX@Demo2026');
  await p.click('button[type=submit]'); await p.waitForSelector('.error');
  check('Officer blocked from Super admin portal', (await p.textContent('.error')).includes("can't sign in as Super admin"));
  await p.click('text=Verification officer'); await p.click('button[type=submit]'); await p.waitForSelector('.otp');
  check('Officer allowed on Verification officer portal', true);

  // 7. Wrong password
  p = await newPage();
  await p.goto(BASE + '/nbfc/login');
  await p.fill('#email', 'nbfc@steelx.dev'); await p.fill('#password', 'nope-Nope-123');
  await p.click('button[type=submit]'); await p.waitForSelector('.error');
  check('Wrong password: generic message', (await p.textContent('.error')) === 'Email or password is incorrect.');
  await p.screenshot({ path: 'shots/nbfc-error.png' });

  // 8. Invite flow
  p = await newPage();
  await p.goto(BASE + '/invite/' + process.env.INVITE);
  await p.waitForSelector('#pw');
  await p.fill('#pw', 'Forge-Ahead-2026'); await p.fill('#pw2', 'Forge-Ahead-2026');
  await p.click('button[type=submit]'); await p.waitForSelector('.qr img');
  await p.waitForTimeout(300);
  await p.screenshot({ path: 'shots/invite-qr.png' });
  const secret = (await p.textContent('.secret')).replace(/\s/g, '');
  const otp = require('child_process').execSync(`python3 -c "import pyotp;print(pyotp.TOTP('${secret}').now())"`).toString().trim();
  for (const [i, d] of [...otp].entries()) await p.locator('.otp input').nth(i).type(d);
  await p.waitForSelector('.codes');
  check('Invite: password → authenticator → 10 backup codes', (await p.$$('.codes span')).length === 10);
  await p.screenshot({ path: 'shots/invite-codes.png' });
  await p.check('input[type=checkbox]'); await p.click('text=Go to the admin panel'); await p.waitForURL('**/home');
  check('Invite finishes signed in', true);

  // 9. Forgot password (test-mode link)
  p = await newPage();
  await p.goto(BASE + '/forgot-password'); await p.fill('#email', 'nbfc@steelx.dev'); await p.click('button[type=submit]');
  await p.click('text=Open reset link'); await p.waitForSelector('#pw');
  await p.fill('#pw', 'Brand-New-Key-88'); await p.fill('#pw2', 'Brand-New-Key-88'); await p.click('button[type=submit]');
  await p.waitForSelector('text=Password changed');
  check('Forgot → reset password', true);

  // 10. Mobile widths
  for (const w of [360, 390, 768]) {
    p = await newPage(w, 800);
    await p.goto(BASE + '/login'); await p.waitForTimeout(400);
    const overflow = await p.evaluate(() => document.documentElement.scrollWidth > window.innerWidth);
    check(`No horizontal scroll at ${w}px`, !overflow);
  }
  p = await newPage(390, 844);
  await p.goto(BASE + '/login'); await p.fill('#phone', '9800000003'); await p.click('button[type=submit]'); await p.waitForSelector('.otp');
  await p.screenshot({ path: 'shots/mobile-otp.png' });

  check('No JavaScript errors on any page', errors.length === 0, errors.join(' | '));
  console.log(results.join('\n'));
  await b.close();
})().catch(e => { console.log(results.join('\n')); console.error('CRASH', e.message); process.exit(1); });

const {chromium}=require('playwright');
const fs=require('fs'), assert=require('assert');
(async()=>{
const browser=await chromium.launch({...(process.env.WORKPLACE_TEST_BROWSER ? {executablePath:process.env.WORKPLACE_TEST_BROWSER} : {}),headless:true});
const page=await browser.newPage({viewport:{width:1440,height:1050}});const errors=[];page.on('pageerror',e=>errors.push(String(e)));
const url=process.env.LEARNINGS_URL; if (!url) throw new Error('Set LEARNINGS_URL to an isolated synthetic fixture server');
await page.goto(url);await page.locator('#nav-learnings').click();await page.waitForFunction(()=>document.querySelector('#learn-state').textContent.includes('observed'));
assert(await page.locator('#learn-list button').count()>3);await page.locator('#learn-list button').first().click();assert(await page.locator('#learn-detail').textContent().then(t=>t.includes('Application to work: not tracked')));

await page.locator('#learn-scope').selectOption('personal');await page.locator('#learn-list button').first().click();assert((await page.locator('#learn-detail').textContent()).includes('redacted'));
await page.locator('#learn-search').fill('no-such-record-123');assert.equal(await page.locator('#learn-list button').count(),0);assert(!(await page.locator('#learn-detail').textContent()).includes('SHA256'));
await page.locator('#learn-reset').click();
await page.locator('[data-learn-tab="pending"]').click();assert(await page.locator('#learn-list button').count()>0);await page.locator('#learn-list button').first().click();assert((await page.locator('#learn-detail').textContent()).includes('pending'));
await page.locator('[data-learn-tab="proposals"]').click();assert(await page.locator('#learn-list button').count()>4);
await page.locator('[data-learn-tab="assessments"]').click();await page.locator('#learn-status').selectOption('none');await page.locator('#learn-list button').first().click();assert((await page.locator('#learn-detail').textContent()).includes('Assessment date: unavailable'));
await page.locator('[data-learn-tab="retrieval"]').click();assert((await page.locator('#learn-retrieval').textContent()).includes('repeated path appearances'));
await page.locator('[data-learn-tab="library"]').click();await page.locator('#learn-search').focus();await page.keyboard.press('Tab');assert.equal(await page.evaluate(()=>document.activeElement.id),'learn-employee');
await page.route('**/api/learnings',route=>route.fulfill({status:503,contentType:'application/json',body:'{}'}));await page.locator('#learn-refresh').click();await page.waitForFunction(()=>document.querySelector('#learn-state').textContent.includes('unavailable'));assert.equal(await page.locator('#learn-list button').count(),0);assert((await page.locator('#learn-coverage').textContent()).includes('Current source coverage unavailable'));
await page.unroute('**/api/learnings');await page.locator('#learn-refresh').click();await page.waitForFunction(()=>document.querySelector('#learn-state').textContent.includes('observed'));
let release;const gate=new Promise(resolve=>release=resolve);await page.route('**/api/learnings',async route=>{await gate;await route.continue();});await page.locator('#learn-refresh').click();await page.waitForFunction(()=>document.querySelector('#learn-state').textContent.includes('Loading'));release();await page.waitForFunction(()=>document.querySelector('#learn-state').textContent.includes('observed'));await page.unroute('**/api/learnings');
for(const width of [390,768,1024,1440]){await page.setViewportSize({width,height:950});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`overflow ${width}`);}
await page.setViewportSize({width:390,height:844});await page.locator('#learn-list button').first().click();assert.equal(await page.evaluate(()=>document.activeElement.id),'learn-detail');
for(const view of ['overview','history','inbox','learnings']){await page.locator('#nav-'+view).click();await page.locator('#'+view+'-view').waitFor({state:'visible'});}
await page.reload();await page.locator('#nav-learnings').click();await page.waitForFunction(()=>document.querySelector('#learn-state').textContent.includes('observed'));
assert.deepEqual(errors,[]);
await browser.close();console.log('Learnings browser checks passed');
})().catch(e=>{console.error(e);process.exit(1)});

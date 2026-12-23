const {chromium}=require('../.tools/browser/node_modules/playwright');
const fs=require('node:fs');
const path=require('node:path');
const {execFileSync}=require('node:child_process');
const root=path.resolve(__dirname,'..');
(async()=>{
  const base=process.argv[2] || 'http://127.0.0.1:8000';
  const out=path.join(root,'docs/evidence/amine/screenshots');
  fs.mkdirSync(out,{recursive:true});
  const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL || 'chrome',headless:true});
  try{
    const context=await browser.newContext({viewport:{width:1600,height:1100},ignoreHTTPSErrors:true});
    const page=await context.newPage();
    const token=fs.readFileSync(path.join(root,'.secrets/sentinel_ops_token'),'utf8').trim();
    await page.goto(base+'/ops/',{waitUntil:'domcontentloaded'});
    await page.getByLabel('Control API token').fill(token);
    await page.getByRole('button',{name:'Connect',exact:true}).click();
    await page.waitForFunction(()=>document.getElementById('bus').textContent==='CONNECTED');
    await page.screenshot({path:path.join(out,'sentinelops-console.png')});
    await page.locator('#action-rows').locator('..').locator('..').screenshot({path:path.join(out,'sentinelops-audit.png')});
    await page.goto('http://127.0.0.1:3000/d/sentinel-ops?from=now-1h&to=now&kiosk',{waitUntil:'commit'});
    await page.waitForFunction(()=>document.body && document.body.innerText.includes('Incident ledger by state'),null,{timeout:60000});
    await page.waitForTimeout(7000);
    await page.screenshot({path:path.join(out,'sentinelops-grafana.png'),fullPage:true});
    if(process.env.ARGOCD_URL){
      const argocd=process.env.ARGOCD_URL;
      const doc=JSON.parse(execFileSync('kubectl',['--context','kind-sentinel-amine','-n','argocd','get','secret','argocd-initial-admin-secret','-o','json'],{encoding:'utf8'}));
      const password=Buffer.from(doc.data.password,'base64').toString('utf8');
      const response=await context.request.post(argocd+'/api/v1/session',{data:{username:'admin',password}});
      if(!response.ok())throw new Error('Argo CD test login failed');
      const session=await response.json();
      await context.addCookies([{name:'argocd.token',value:session.token,url:argocd,httpOnly:true,secure:true}]);
      await page.goto(argocd+'/applications/argocd/sentinel-ops',{waitUntil:'domcontentloaded'});
      await page.waitForFunction(()=>document.body && document.body.innerText.includes('Healthy'),null,{timeout:60000});
      await page.waitForTimeout(5000);
      await page.screenshot({path:path.join(out,'argocd-healthy.png'),fullPage:true});
    }
    console.log('Captured live SentinelOps, audit and Grafana screenshots'+(process.env.ARGOCD_URL?' plus Argo CD.':'.'));
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});

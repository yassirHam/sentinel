// Builds the complete delivery report from successful, timestamped evidence.
const fs=require('node:fs');
const path=require('node:path');
const {pathToFileURL}=require('node:url');
const {chromium}=require('../.tools/browser/node_modules/playwright');
const root=path.resolve(__dirname,'..');
const docs=path.join(root,'docs');
function read(name){const data=JSON.parse(fs.readFileSync(path.join(docs,'evidence/amine',name),'utf8'));if(data.result!=='PASS')throw new Error(name+' is not successful');return data;}
const ops=read('ops-integration.json'), platform=read('platform.json'), validation=read('validation.json'), monitoring=read('observability.json');
const recovery=ops.checks.real_alertmanager_to_bus_to_verified_recovery;
const dr=ops.checks.online_backup_and_isolated_disaster_restore;
const load=ops.checks.concurrent_load;
const passed=Number(validation.checks.python_suite.stdout.match(/(\d+) passed/)[1]);
const policies=[...validation.checks.policy_suites.stdout.matchAll(/Test Summary:\s*(\d+) tests passed/g)].reduce((sum,m)=>sum+Number(m[1]),0);
const date=ops.finished_at.slice(0,10);
const escape=s=>String(s).replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;');
const table=(headers,rows)=>`<table><thead><tr>${headers.map(x=>`<th>${escape(x)}</th>`).join('')}</tr></thead><tbody>${rows.map(row=>`<tr>${row.map(x=>`<td>${escape(x)}</td>`).join('')}</tr>`).join('')}</tbody></table>`;
const oldHtml=fs.readFileSync(path.join(docs,'amine_observability_report.html'),'utf8');
const style=oldHtml.match(/<style>([\s\S]*?)<\/style>/)[1];
let pageCount=0;
function page(label,title,body){return `<section class="page"><header>SENTINEL <span>AMINE / COMPLETE DELIVERY / ${date}</span></header><div class="eyebrow">${label}</div><h1>${title}</h1>${body}<footer>Amine Essaouiqui · TDIA3 <span>${++pageCount}</span></footer></section>`;}
const coverage=[
 ['Backend API','Authenticated incident lifecycle, bounded validation, deduplication, audit UI','Verified locally'],
 ['Event bus','Redis Streams, transactional outbox, receipts, reclaim, DLQ, independent consumer','Verified locally'],
 ['Observability','Prometheus, Grafana, Loki, Alloy, Alertmanager and control-plane telemetry','Verified locally'],
 ['SentinelOps','Real alert detection, guarded automatic local recovery, verification and compensation','Verified locally'],
 ['Deployment rollback','Argo Git revert and standalone failed-rollout compensation','Verified on kind'],
 ['Rotations','Argo app/project/RBAC/chart and Kyverno credential policy','Verified on kind'],
 ['Integration / chaos / DR','Broker loss, consumer crash, bad event/image, load, backup and isolated restore','Verified locally'],
 ['Cross-specialty review','A teammate must review the implementation','Team action required'],
];
let html=`<!doctype html><html lang="en"><meta charset="utf-8"><title>Sentinel — Amine complete implementation report</title><style>${style}
.page h1{font-size:30px}.page ul,.page ol{padding-left:21px}.page li{margin:7px 0}.flow{line-height:2}.compact{font-size:12px}.page:last-child{font-size:13px;line-height:1.5}.figure-note{font-size:11px;color:#53677c}.page img{max-height:620px}
</style><body>`;
html+=page('Backend / SentinelOps / Observability','From detection<br>to verified recovery',`
<p class="lead">Complete local implementation of Amine's assignment<br>with measured tests, GitOps, chaos experiments and recovery evidence</p>
<div class="hero"><div class="badge">IMPLEMENTED & VERIFIED LOCALLY</div><h2>Engineering delivery report</h2><p>Amine Essaouiqui · TDIA3<br>Sentinel — Cloud-native AI operations platform<br>Supervisor: Abdelkhalek Bahri</p></div>
<div class="numbers"><div class="number"><strong>${passed}</strong><span>Python tests passed</span></div><div class="number"><strong>${policies}</strong><span>Policy assertions passed</span></div><div class="number"><strong>${recovery.detection_and_recovery_seconds}s</strong><span>Observed detection + recovery</span></div></div>
<h2>Delivered outcome</h2><p>A real Alertmanager notification creates a durable incident, enters a Redis event stream, triggers an allowlisted response, verifies health and records a resolved incident. Failed deployment candidates recover through a guarded rollback or a Git revert.</p>
<div class="note">This report covers the implementable Amine tasks in Sentinel_Repartition.pdf. Results are from local Docker and an isolated Kubernetes lab. AWS/EKS execution and human peer review are identified separately.</div>
<p class="small">Repository: github.com/yassirHam/sentinel · Base: bcc452a<br>Branch: feat/amine-observability · Test date: ${date}</p>`);
html+=page('01 / Assignment coverage','What was assigned.<br>What was delivered.',`
<p>The PDF assigns Amine Backend, SentinelOps and Observability, plus Argo CD/Kyverno rotations and shared integration, chaos and disaster-recovery work. The delivery implements that scope as a reproducible local reference platform.</p>
${table(['Area','Concrete delivery','Evidence status'],coverage)}
<h2>Integration boundaries</h2><p>The existing FastAPI service, Terraform, application Helm chart, CI and GitOps foundation were extended. The work adds an opt-in control-plane overlay and a dedicated operations Helm chart, preserving the monitoring-only startup path.</p>
<p class="small">The original Month 2 observability report is retained as historical evidence. This combined report supersedes its list of later implementation milestones.</p>`);
html+=page('02 / Architecture','Durable intake.<br>Independent consumers.',`
<div class="flow">Prometheus → Alertmanager → authenticated incident API<br>Incident + outbox commit → Redis Streams → SentinelOps consumer<br>Allowlist + mode + cooldown → recover → verify → resolve / compensate<br>JSON logs → Alloy → Loki → Grafana</div>
<h2>Backend and bus</h2><ul><li>SQLite WAL ledger with full synchronization and transactional incident/outbox writes.</li><li>Typed, token-authenticated REST endpoints for intake, lifecycle, events, actions and response mode.</li><li>Fingerprint/start-time deduplication, including resolved-before-firing delivery.</li><li>Self-contained versioned event envelopes for other team consumers.</li><li>At-least-once delivery, UUID receipt deduplication, abandoned-message reclaim and three-attempt dead-lettering.</li><li>Unconfirmed publications are reconciled after 30 seconds.</li></ul>
<h2>Safe response boundary</h2><p>Observation is the default. Automatic recovery accepts only the allowlisted Sentinel alerts and an active, explicitly enabled local injected fault. It uses a fixed loopback health target and executes no event-supplied command or URL.</p>
<div class="note">The local recovery adapter snapshots runtime fault settings, checks readiness and actual work, and compensates on failed verification. Production fault injection remains disabled.</div>`);
html+=page('03 / Backend and SentinelOps tests','The complete<br>incident path passed.',`
${table(['Executed scenario','Observed result'],[
 ['Unauthorized control requests','Rejected with HTTP 401'],['Idempotent incident intake','One occurrence and outbox event per dedupe key'],
 ['Broker outage','Incidents accepted durably; work endpoint remained healthy'],['Broker recovery','Pending events published and consumed'],
 ['Independent consumer','Received the self-contained version 1.0 event'],['Consumer crash simulation','Abandoned message reclaimed; action not repeated'],
 ['Poison event','Retried, then dead-lettered after three attempts'],['Real Alertmanager detection','Incident created and response verified'],
 ['Action guard','Manual-source attempt denied'],['Persistence','Incident and resolution survived API/Redis restart'],
 ])}
<h2>Measured autonomous recovery</h2><p>Detection and verified recovery completed in <strong>${recovery.detection_and_recovery_seconds} seconds</strong> in this run. HTTP responses during the experiment were ${escape(JSON.stringify(recovery.http_counts))}. The resulting incident was resolved with a persisted successful action.</p>
<p class="small">Incident: ${escape(recovery.incident.id)}<br>Action: ${escape(recovery.action.id)}<br>Run: ${escape(ops.started_at)} → ${escape(ops.finished_at)}</p>`);
html+=page('04 / Rotations and rollback','GitOps and security<br>tested against Kubernetes.',`
${table(['Live platform check','Result'],[
 ['Cluster','Isolated kind-sentinel-amine / Kubernetes 1.36.4'],['Kyverno admission','2 approved cases admitted; 3 plaintext cases denied'],
 ['Argo CD initial sync','Operations chart became Synced + Healthy'],['Drift repair','Manual LOG_LEVEL change reverted to Git state'],
 ['Git-driven rollout','Committed configuration change deployed'],['Bad Git candidate','Unavailable image detected'],
 ['Git rollback','Revert restored a healthy desired state'],['Least privilege','API account cannot patch Deployments; API token not mounted'],
 ['Standalone rollout guard','Failed candidate automatically restored to original image'],
 ])}
<h2>Rollback ownership</h2><p>Argo-managed workloads roll back through Git. The standalone rollout guard refuses those workloads, previews by default, requires an explicit local context and workload opt-in, and checks resourceVersion before changing images.</p>
<p class="small">Successful Git rollout: ${escape(platform.checks.git_driven_rollout.revision)}<br>Recovery Git revision: ${escape(platform.checks.gitops_rollback_by_revert.recovery_revision)}<br>Guard result: ${escape(platform.checks.guarded_rollout_auto_rollback.result)}<br>All test pushes stayed in the in-cluster Git fixture.</p>`);
html+=page('05 / Chaos and disaster recovery','Failure is exercised.<br>Recovery is measured.',`
${table(['Experiment / measurement','Actual result'],[
 ['Concurrent work requests',`${load.http_200}/${load.requests} successful; concurrency ${load.concurrency}`],
 ['Work latency p50',`${load.p50_seconds} seconds`],['Work latency p95',`${load.p95_seconds} seconds`],
 ['Restored database integrity',dr.integrity],['Restored incidents',dr.incidents],['Restored events',dr.events],
 ['Isolated restore time',`${dr.restore_seconds} seconds`],['API/broker restart recovery',`${ops.checks.service_and_broker_restart_preserves_ledger.recovery_seconds} seconds`],
 ])}
<h2>What the DR test proves</h2><p>A real online SQLite backup was exported, restored into a new isolated database, checked for integrity and compared by record counts. Existing databases are never overwritten by the restore tool. The live API and broker were also restarted to verify persisted incident state.</p>
<div class="note">These are workstation measurements from a controlled local lab. They are not a production SLA, guaranteed RPO, cross-region test or cloud recovery claim.</div>
<h2>Interpreting the screenshots</h2><p>Dead-letter counts are intentionally injected invalid-event fixtures. Open manual incidents are demonstration records. Audit counts include repeated validation runs; the measured run is identified by its timestamped evidence file.</p>`);
html+=page('06 / Validation','Code and configuration<br>checks passed.',`
${table(['Check','Verified outcome'],[
 ['Python suite',`${passed} passed, no skipped tests`],['Ruff','Passed'],['Kyverno CLI suites',`${policies} assertions passed`],
 ['Helm lint','Both application and operations charts passed'],['GitHub workflow lint','actionlint passed'],
 ['Native monitoring tools','Prometheus rules/config, Loki, Alloy, Alertmanager and webhook config passed'],
 ['Monitoring regression','5 targets UP; 15 dashboard queries; alerts routed and resolved'],
 ['Platform experiment',`${Object.keys(platform.checks).length} live checks passed`],['Windows dependency lock','Fresh hash-locked install plan resolved'],
 ])}
<p class="small">Python emitted one upstream Starlette/httpx deprecation warning. A shared Windows temporary-directory permission issue was avoided by giving the test suite a unique workspace temp directory.</p>
<h2>Repeat the verification</h2><pre>python scripts/verify_amine.py\npython scripts/ops_integration.py --screenshots\npython scripts/amine_platform.py bootstrap\npython scripts/amine_platform.py test</pre>
<p class="small">On this workstation add --service http://127.0.0.1:18000 to the integration test. Full commands, secret handling and recovery procedures are in docs/amine_backend_sentinelops.md.</p>`);
const figures=[
 ['amine/screenshots/sentinelops-console.png','The incident control console','Authenticated local console with broker state, outbox, incident ledger and response mode. The token input is masked.'],
 ['amine/screenshots/sentinelops-audit.png','A persisted response audit','Real audit records from the running API: observation decisions, denied requests and verified recoveries.'],
 ['amine/screenshots/sentinelops-grafana.png','Operations telemetry and logs','Live Redis/worker health, queue state, incident counts and structured audit logs in Grafana. Orange dead-letter counts are intentional chaos fixtures.'],
 ['amine/screenshots/argocd-healthy.png','The recovered GitOps application','Argo CD displays the operations application after the failed candidate was reverted and health recovered.'],
 ['screenshots/fault-grafana.png','The observability foundation','Recorded controlled fault from the initial observability delivery: readiness zero, 100% work errors and firing alerts. The completed code also passed a fresh monitoring regression.'],
 ];
for(const [file,title,caption] of figures){
  const bytes=fs.readFileSync(path.join(docs,'evidence',file));
  html+=page('Real browser evidence',title,`<p>${escape(caption)}</p><figure><img src="data:image/png;base64,${bytes.toString('base64')}" alt="${escape(title)}"><figcaption>${escape(file)} · Full-resolution PNG supplied separately.</figcaption></figure>`);
}
html+=page('07 / Handover','Ready for team review<br>and cloud integration.',`
${table(['Interface / artifact','Location'],[
 ['Incident console','http://127.0.0.1:18000/ops/'],['Operations dashboard','http://127.0.0.1:3000/d/sentinel-ops'],
 ['Service dashboard','http://127.0.0.1:3000/d/sentinel-observability'],['Implementation runbook','docs/amine_backend_sentinelops.md'],
 ['Machine-readable evidence','docs/evidence/amine/'],['Source branch','feat/amine-observability'],
 ])}
<h2>Production boundary</h2><p>The reference ledger is single-writer SQLite; the local Redis broker relies on its trusted network. Before shared deployment, integrate the team's PostgreSQL foundation, broker authentication/TLS, off-machine backups, retention, secrets management and high availability. The local recovery adapter is restricted to injected faults.</p>
<h2>Team and external actions</h2><p>The PDF requires review by another specialty. Hosted CI must be observed after publication. AWS/EKS execution, real on-call destinations and regional DR require the team's environment and credentials; this report claims only the executions evidenced locally.</p>
<h2>Technical references</h2><p class="small"><a href="https://redis.io/docs/latest/develop/data-types/streams/">Redis Streams and consumer groups</a><br><a href="https://redis.io/docs/latest/commands/XAUTOCLAIM/">Pending-entry recovery</a><br><a href="https://argo-cd.readthedocs.io/en/stable/user-guide/sync-options/">Argo CD sync behavior</a><br><a href="https://kyverno.io/docs/policy-types/validating-policy/">Kyverno ValidatingPolicy</a></p>`);
html+='</body></html>';
const htmlPath=path.join(docs,'amine_full_report.html');
fs.writeFileSync(htmlPath,html,'utf8');
const md=`# Sentinel — Amine Essaouiqui: complete delivery report\n\nDate: ${date}. Branch: feat/amine-observability. Scope: locally verified reference implementation.\n\n## Assignment coverage\n\n| Area | Delivery | Status |\n|---|---|---|\n${coverage.map(row=>`| ${row.join(' | ')} |`).join('\n')}\n\n## Executed results\n\n- ${passed} Python tests passed, no skips; one upstream deprecation warning.\n- ${policies} policy assertions passed; five live admission requests produced the expected decisions.\n- Both Helm charts, Ruff, actionlint and native monitoring checks passed.\n- Real Alertmanager → incident API → Redis → guarded recovery completed in ${recovery.detection_and_recovery_seconds} seconds.\n- Broker outage/replay, an independent consumer, consumer crash/reclaim and poison-event dead-lettering passed.\n- Argo CD sync, drift repair, Git rollout, bad-candidate detection and Git-revert recovery passed.\n- The standalone deployment guard restored the original image after a failed candidate.\n- Concurrent load: ${load.http_200}/${load.requests} successful, p50 ${load.p50_seconds}s and p95 ${load.p95_seconds}s.\n- Restored database: integrity ${dr.integrity}, ${dr.incidents} incidents, ${dr.events} events; local restore ${dr.restore_seconds}s.\n- Monitoring regression: five UP targets, 15 Grafana queries and alert resolution passed.\n\n## Evidence and screenshots\n\n[Backend and recovery evidence](evidence/amine/ops-integration.json) · [Platform evidence](evidence/amine/platform.json) · [Validation](evidence/amine/validation.json) · [Monitoring regression](evidence/amine/observability.json)\n\n${figures.map(([file,title,caption])=>`### ${title}\n\n${caption}\n\n![${title}](evidence/${file})`).join('\n\n')}\n\n## Handover\n\n[Full PDF](amine_full_report.pdf) · [Runbook](amine_backend_sentinelops.md)\n\nOpen http://127.0.0.1:18000/ops/ and use the local token file. Grafana: http://127.0.0.1:3000/d/sentinel-ops.\n\nThe implementation defaults to observation. Production cloud execution, human cross-specialty review, broker TLS/authentication, HA and regional DR are outside the local verification claim. Hosted CI must be checked after publication. Dead-letter counters and open manual records in screenshots are validation fixtures.\n`;
fs.writeFileSync(path.join(docs,'amine_full_report.md'),md,'utf8');
(async()=>{
 const browser=await chromium.launch({channel:process.env.BROWSER_CHANNEL||'chrome',headless:true});
 try{
  const page=await browser.newPage();
  await page.goto(pathToFileURL(htmlPath).href);
  await page.evaluate(()=>Promise.all([...document.images].map(img=>img.decode())));
  const overflow=await page.evaluate(()=>[...document.querySelectorAll('.page')].flatMap((section,index)=>{
    const footer=section.querySelector('footer').getBoundingClientRect();
    const bottom=Math.max(...[...section.children].filter(x=>x.tagName!=='FOOTER').map(x=>x.getBoundingClientRect().bottom));
    return section.getBoundingClientRect().height>1124||bottom>footer.top-8?[{page:index+1,height:section.getBoundingClientRect().height,bottom,footer:footer.top}]:[];
  }));
  if(overflow.length)throw new Error('Report overflow: '+JSON.stringify(overflow));
  await page.pdf({path:path.join(docs,'amine_full_report.pdf'),format:'A4',printBackground:true,preferCSSPageSize:true});
  console.log('Generated complete report: '+pageCount+' pages.');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});

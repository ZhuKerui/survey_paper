// Run against tests_v2/preview_server.py, never a real paid-API instance.
const fs=require('node:fs/promises');
const path=require('node:path');
const os=require('node:os');
const {spawn}=require('node:child_process');
const assert=require('node:assert/strict');
const {chromium}=require(process.argv[4]||'playwright');
let base=process.argv[2];
const output=process.argv[3]||path.join(os.tmpdir(),'paper-atlas-v2-browser');
const A='a'.repeat(40),B='b'.repeat(40),C='c'.repeat(40),D='d'.repeat(40),E='e'.repeat(40),F='f'.repeat(40);
(async()=>{
  let fixture;
  if(base==='--spawn'){
    const root=path.resolve(__dirname,'..');
    fixture=spawn(path.join(root,'.venv/bin/python'),[path.join(__dirname,'preview_server.py')],{cwd:root,stdio:['ignore','pipe','pipe']});
    base=await new Promise((resolve,reject)=>{
      let data='';const timer=setTimeout(()=>{fixture.kill('SIGINT');reject(Error('Preview server did not start'));},10000);
      fixture.stdout.on('data',chunk=>{data+=chunk.toString();if(data.includes('\n')){clearTimeout(timer);try{resolve(JSON.parse(data.split('\n')[0]).url);}catch(error){reject(error);}}});
      fixture.on('error',error=>{clearTimeout(timer);reject(error)});
      fixture.on('exit',code=>{if(!data){clearTimeout(timer);reject(Error('Preview server exited '+code));}});
    });
  }
  assert.ok(base&&/^http:\/\/(127\.0\.0\.1|localhost):\d+\/?$/.test(base),'Use a temporary local preview URL');
  await fs.mkdir(output,{recursive:true});
  const installedChrome='/Applications/Google Chrome.app/Contents/MacOS/Google Chrome';
  let executablePath;
  try{await fs.access(installedChrome);executablePath=installedChrome;}catch{}
  let browser;
  try{
    browser=await chromium.launch({headless:true,...(executablePath?{executablePath}:{})});
    const page=await browser.newPage({viewport:{width:1440,height:1050},acceptDownloads:true});
    const errors=[];page.on('pageerror',error=>errors.push(error.message));
    await page.goto(base);
    await page.waitForFunction(()=>state.workspace&&document.getElementById('workspace-select').value);
    await page.locator('#workspace-name').fill('Browser acceptance');
    await page.locator('#new-workspace').click();
    await page.waitForFunction(()=>state.workspace?.name==='Browser acceptance'&&state.workspace.importedIds.length===0);
    assert.equal(await page.locator('#s2-interval').inputValue(),'1.1');
    const waitTask=async kind=>{
      await page.waitForFunction(kind=>{
        const task=state.tasks.find(t=>t.kind===kind);
        return task&&!['running','cancelling'].includes(task.status)&&!state.starting;
      },kind);
      const task=await page.evaluate(kind=>state.tasks.find(t=>t.kind===kind),kind);
      assert.equal(task.status,'completed',task.error||task.message);
      return task;
    };
    const download=async filename=>{
      const event=page.waitForEvent('download');
      await page.locator('#export').click();
      const file=await event;
      assert.equal(file.suggestedFilename(),'paper-atlas-v2.zip');
      await file.saveAs(path.join(output,filename));
      await waitTask('export');
    };
    const csv='简称,论文标题,paperId\r\n原始 A,Paper A,'+A+'\r\n原始 B,Paper B,'+B+'\r\n';
    await page.locator('#csv-file').setInputFiles({name:'papers.csv',mimeType:'text/csv',buffer:Buffer.from('\ufeff'+csv)});
    await page.locator('#import-csv').click();await waitTask('import');
    assert.equal(await page.locator('#imported-count').innerText(),'2');
    assert.equal(await page.locator('#discovered-count').innerText(),'0');
    assert.equal(await page.locator('#passed-count').innerText(),'2');
    assert.equal(await page.locator('#filter').isDisabled(),true);
    await download('seeds-only.zip');

    await page.locator('#discover').click();const discovered=await waitTask('discover');
    assert.equal(discovered.stats.metadata.checked,2);
    assert.equal(discovered.stats.metadata.improved,1);
    assert.equal(discovered.stats.metadata.unchanged,1);
    await page.locator('#discover-meter').getByText(/阶段 2\/2 · 补齐元数据/).waitFor();
    await page.locator('#discover-task .metadata-report').getByText(/1 篇获得新数据/).waitFor();
    assert.match(await page.locator('#discover-task .metadata-report').innerText(),/1 篇未获得新数据/);
    assert.equal(await page.locator('#discovered-count').innerText(),'2');
    await page.locator('[data-list="pending"]').click();
    await page.locator(`[data-edit="${D}"]`).click();
    await page.locator('#edit-abstract').fill('手动补充的摘要');
    await page.locator('#edit-date').fill('2026-01-02');
    await page.locator('#save-metadata').click();
    await page.waitForFunction(id=>state.workspace.papers[id].date==='2026-01-02',D);

    await page.locator('#filter-query').fill('GUI agents memory');
    await page.locator('#effort').selectOption('high');
    await page.locator('#concurrency').fill('2');
    await page.locator('#judgments').fill('3');
    await page.locator('#filter').click();
    const filtered=await waitTask('filter');
    assert.equal(filtered.progress.done,6);
    assert.equal(await page.locator('#passed-count').innerText(),'3');
    assert.match(await page.locator('#discover-task .metadata-report').innerText(),/1 篇获得新数据/);
    await page.locator('[data-list="rejected"]').click();
    await page.locator(`[data-review="${C}"]`).click();
    await page.waitForFunction(id=>state.workspace.papers[id].assessment.reviewAccepted===true,C);
    await page.locator('[data-list="passed"]').click();
    assert.equal(await page.locator('#passed-count').innerText(),'4');
    const manualCard=page.locator('.paper').filter({has:page.locator(`.paper-id`,{hasText:C})});
    assert.match(await manualCard.innerText(),/相关率 0%/);
    assert.equal(await page.locator(`[data-review="${A}"]`).count(),0);
    await download('manual-promotion.zip');
    await page.locator(`[data-review="${D}"]`).click();
    await page.waitForFunction(id=>state.workspace.papers[id].assessment.reviewAccepted===false,D);
    await download('manual-rejection.zip');

    await page.locator('#open-history').click();
    await page.locator(`[data-restore-task="${filtered.id}"]`).click();
    await page.waitForFunction(()=>document.getElementById('history-panel').hidden);
    assert.equal(await page.locator('#filter-query').inputValue(),'GUI agents memory');
    assert.equal(await page.locator('#effort').inputValue(),'high');
    assert.equal(await page.locator('#judgments').inputValue(),'3');
    assert.equal(await page.evaluate(id=>rate(state.workspace.papers[id]),A),1);
    await page.locator('.settings>summary').click();
    await page.locator('#s2-interval').fill('2.5');await page.locator('#save-settings').click();
    await page.locator('#settings-status').getByText(/已保存.*2.5 秒/).waitFor();
    await page.reload();
    await page.waitForFunction(()=>state.workspace&&document.getElementById('s2-interval').value==='2.5');
    assert.equal(await page.locator('#imported-count').innerText(),'2');
    assert.equal(await page.locator('#passed-count').innerText(),'3');
    assert.match(await page.locator('#discover-task .metadata-report').innerText(),/1 篇获得新数据/);
    for(const kind of ['import','discover','filter','export']){
      await page.locator('#'+kind+'-module').screenshot({path:path.join(output,kind+'-desktop.png')});
    }
    await page.setViewportSize({width:390,height:844});
    for(const kind of ['import','discover','filter','export']){
      await page.locator('#'+kind+'-module').screenshot({path:path.join(output,kind+'-mobile.png')});
    }
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true,'No mobile horizontal overflow');
    await page.locator('#open-history').click();
    await page.locator(`[data-delete-task="${filtered.id}"]`).click();
    await page.waitForFunction(id=>state.workspace.papers[id].assessment===null,D);
    assert.equal(await page.locator('#passed-count').innerText(),'2');
    assert.equal(await page.evaluate(id=>rate(state.workspace.papers[id]),A),1);
    // A separate workspace isolates default partial export and strict pagination gain.
    await page.locator('#workspace-name').fill('Strict graph acceptance');
    await page.locator('#new-workspace').click();
    await page.waitForFunction(()=>state.workspace?.name==='Strict graph acceptance'&&state.workspace.importedIds.length===0);
    assert.equal(await page.locator('#strict-pagination').isChecked(),false);
    await page.locator('#csv-file').setInputFiles({name:'graph.csv',mimeType:'text/csv',buffer:Buffer.from('title,paperId\nPaper E,'+E+'\nPaper F,'+F+'\n')});
    await page.locator('#import-csv').click();await waitTask('import');
    await download('batch-only.zip');
    let graph=await page.evaluate(()=>state.tasks.find(t=>t.kind==='export').stats.graph);
    assert.equal(graph.requests,0);assert.equal(graph.skippedDirections,1);
    assert.equal(await page.evaluate(()=>state.tasks.find(t=>t.kind==='export').stats.edges),0);
    await page.locator('#strict-pagination').check();
    await download('strict-pagination.zip');
    graph=await page.evaluate(()=>state.tasks.find(t=>t.kind==='export').stats.graph);
    assert.equal(graph.requests,1);assert.equal(graph.papersWithNewEdges,1);assert.equal(graph.newInternalEdges,1);
    assert.ok(graph.elapsedSeconds>0);
    await page.reload();await page.waitForFunction(()=>state.workspace?.name==='Strict graph acceptance');
    assert.equal(await page.locator('#strict-pagination').isChecked(),true);
    const graphText=await page.locator('#export-task [aria-label="引用图补查结果"]').innerText();
    assert.match(graphText,/分页补查请求 1 次/);assert.match(graphText,/新增清单内引用边 1 条/);
    await page.setViewportSize({width:1440,height:1050});
    await page.locator('#export-module').screenshot({path:path.join(output,'strict-export-desktop.png')});
    await page.setViewportSize({width:390,height:844});
    await page.locator('#export-module').screenshot({path:path.join(output,'strict-export-mobile.png')});
    assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),true);
    assert.deepEqual(errors,[]);
    console.log(JSON.stringify({success:true,downloads:['seeds-only.zip','manual-promotion.zip','manual-rejection.zip','batch-only.zip','strict-pagination.zip'],output,
      checks:'CSV import → direct export → discover → metadata edit → repeated AI judgments → manual moves → export → history → reload → 390px layout'}));
  }finally{if(browser)await browser.close();if(fixture)fixture.kill('SIGINT');}
})().catch(error=>{console.error(error);process.exitCode=1});

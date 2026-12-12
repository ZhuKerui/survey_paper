const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const nodes=new Map(),handlers={};
function node(id){
  if(!nodes.has(id))nodes.set(id,{value:'',textContent:'',innerHTML:'',hidden:false,disabled:false,checked:false,files:[],dataset:{},
    classList:{toggle(){}},setAttribute(){},insertAdjacentHTML(position,html){this.innerHTML+=html},remove(){},append(){},focus(){},scrollIntoView(){},showModal(){this.open=true},close(){this.open=false}});
  return nodes.get(id);
}
const context=vm.createContext({document:{getElementById:node,querySelectorAll:()=>[],addEventListener:(name,fn)=>{handlers[name]=fn},createElement:()=>({click(){}})},
  window:{location:{hash:''},history:{pushState(){}},addEventListener(){}},
  URL,Map,Set,TextDecoder,Uint8Array,FormData,setTimeout:()=>{},clearTimeout:()=>{},console,
  localStorage:{setItem(){},getItem(){return null}},fetch:async()=>({ok:true,json:async()=>({})})});
const source=fs.readFileSync(__dirname+'/../static_v2/app.js','utf8').replace(/\ninitialize\(\);\s*$/,'\n');
assert.doesNotMatch(fs.readFileSync(__dirname+'/../static_v2/index.html','utf8'),/clear-cache|清除.*查询缓存/);
assert.doesNotMatch(source,/\/api\/cache\/clear/);
vm.runInContext(source,context);
const run=code=>vm.runInContext(code,context);
(async()=>{
  run(`
    const seed={paperId:'seed',title:'Seed',label:'Seed',url:'https://example.org/seed',abstract:'Seed abstract',citationCount:0,date:'2025-01-02',imported:true,relevance:null,assessment:null,metadataMissing:[],sources:[],references:null,citations:null,coverage:{}};
    const discovered=(id,assessment)=>({...seed,paperId:id,title:id,label:id,imported:false,assessment,sources:[{paperId:'seed',kind:'references'}]});
    state.workspace={id:'workspace',prefilter:{screeningScope:'expanded'},importedIds:['seed'],imports:[{id:'row',status:'resolved',input:{title:'Seed'},candidates:[]}],papers:{seed,
      yes:discovered('yes',{relevant:true,votes:{relevant:1,valid:3,failed:1},reason:'Yes'}),
      manual:discovered('manual',{relevant:false,reviewAccepted:true,votes:{relevant:0,valid:3,failed:0},reason:'No'}),
      rejected:discovered('rejected',{relevant:true,reviewAccepted:false,reason:'Yes'}),
      pending:discovered('pending',null),failed:discovered('failed',{relevant:null,error:true,reason:'Offline',votes:{relevant:0,valid:0,failed:3}})}};
  `);
  node('relevance-threshold').value='0';node('allow-empty-date').checked=true;run('setPrefilterInputs(appliedPrefilter());render()');
  assert.equal(run('lists().scored.length'),3);
  assert.equal(run('exportPapers().length'),1);
  assert.equal(run('lists().failed.length'),1);
  assert.equal(run('lists().pending.length'),2);
  assert.equal(run('rate(seed)'),null);
  assert.equal(run("rate(state.workspace.papers.manual)"),0);
  assert.match(node('papers').innerHTML,/相关率 100%/);
  assert.doesNotMatch(node('papers').innerHTML,/筛选通过|不通过|人工复核|data-review=/);
  assert.match(node('papers').innerHTML,/相关率 33.3%/);
  assert.match(node('papers').innerHTML,/1 个候选失败/);
  assert.doesNotMatch(node('papers').innerHTML,/次请求失败/);
  assert.match(node('papers').innerHTML,/相关率 0%/);
  assert.doesNotMatch(run('paperCard(seed)'),/data-review=/);
  assert.equal(run('filterCandidates().some(p=>p.imported)'),true);
  assert.equal(node('complete-graph').disabled,false,'Originals are exportable without prior AI/discovery');
  assert.equal(node('export').disabled,true,'ZIP requires a prepared graph first');
  assert.match(node('export-count').textContent,/1 篇论文 · 导入 1/);
  assert.equal(node('selection-ai').hidden,true);
  node('include-discovered').checked=true;node('include-discovered').onchange();
  assert.equal(run('exportPapers().length'),6,'No filtering includes unscored discoveries');
  node('filter-level').value='prefilter';node('filter-level').onchange();
  for(const scope of [{sourceId:'seed'},{direction:'citations'}]){
    context.changedDiscoveryScope=scope;
    assert.equal(run('inspectionSignature(inspectionParams())===inspectionSignature({...inspectionParams(),...changedDiscoveryScope})'),false);
  }
  assert.match(run("paperCard({...seed,title:'<img src=x onerror=alert(1)>',url:'javascript:alert(1)'})"),/&lt;img/);
  assert.doesNotMatch(run("paperCard({...seed,url:'javascript:alert(1)'})"),/href="javascript:/);
  assert.match(run("paperTableRow({...seed,venue:'<b>ICLR</b>'},0)"),/class="import-venue">&lt;b&gt;ICLR&lt;\/b&gt;/);
  assert.match(run("paperTableRow(seed,0)"),/class="import-venue">未提供/);

  // PDF links and the group checkbox use the same provided/not-provided definition.
  for(const pdf of [null,{},[],{url:null},{url:''},{url:'  '},{url:1},{url:'javascript:alert(1)'},{url:'/paper.pdf'},
                    {url:'https:///paper.pdf'},{url:'https://example.org:invalid/paper.pdf'},{url:'https://exa mple.org/a.pdf'}]){
    const value=JSON.stringify(pdf);
    assert.equal(run(`openAccessPdfLink({openAccessPdf:${value}})`),'#');
    assert.match(run(`paperTableRow({...seed,openAccessPdf:${value}},0)`),/class="paper-pdf"><span class="meta">未提供/);
    assert.match(run(`prefilterReasons({...seed,openAccessPdf:${value}},{...defaultPrefilter(),requirePdf:true}).join(' ')`),/未提供 PDF 链接或可推导的 PDF 候选/);
  }
  const pdfRow=run('paperTableRow({...seed,openAccessPdf:{url:\'https://example.org/paper.pdf?x=1&y=2\'}},0)');
  assert.match(pdfRow,/class="paper-pdf"><div class="pdf-candidate"><a href="https:\/\/example.org\/paper.pdf\?x=1&amp;y=2" target="_blank" rel="noopener noreferrer">查看 PDF/);
  assert.equal(run('prefilterReasons({...seed,openAccessPdf:{url:" https://example.org/paper.pdf "}},{...defaultPrefilter(),requirePdf:true}).length'),0);
  run(`
    const beforePdfWorkspace=JSON.parse(JSON.stringify(state.workspace));
    state.workspace.papers.seed.openAccessPdf={url:'https://example.org/seed.pdf'};
    state.workspace.papers.yes.openAccessPdf=null;
    state.workspace.papers.yes.pdfCandidates=[{url:'https://arxiv.org/pdf/2501.12345',source:'arxiv',inferred:true}];
    render();
  `);
  assert.match(node('import-table-body').innerHTML,/seed\.pdf/);
  assert.match(node('discovery-table-body').innerHTML,/arxiv\.org\/pdf\/2501\.12345/);
  assert.match(node('discovery-table-body').innerHTML,/arXiv · 推导候选/);
  assert.equal(run('state.workspace.papers.yes.openAccessPdf'),null);
  assert.equal(node('require-pdf').checked,false);
  node('require-pdf').checked=true;node('require-pdf').onchange();
  assert.equal(Number(node('prefilter-included').textContent),2);
  assert.equal(run('filterCandidates().length'),6,'The PDF draft does not silently apply to AI');
  assert.match(run('prefilterSummary(prefilterFilters())'),/PDF provided/);
  assert.equal(node('filter').disabled,true);
  let pdfPayload;
  const pdfWorkspace=JSON.parse(run('JSON.stringify(state.workspace)'));
  context.fetch=async(path,options)=>{
    assert.match(path,/\/prefilter$/);pdfPayload=JSON.parse(options.body);
    return {ok:true,json:async()=>({...pdfWorkspace,prefilter:pdfPayload})};
  };
  await node('prefilter-form').onsubmit({preventDefault(){}});
  assert.equal(pdfPayload.groups[0].requirePdf,true);
  assert.deepEqual(JSON.parse(run('JSON.stringify(filterCandidates().map(p=>p.paperId))')),['seed','yes']);
  assert.deepEqual(JSON.parse(run('JSON.stringify(exportPapers().map(p=>p.paperId))')),['seed','yes']);
  node('add-prefilter-group').onclick();
  assert.equal(node('require-pdf-1').checked,false,'Each group starts unrestricted');
  assert.equal(Number(node('prefilter-included').textContent),6,'Another OR branch can allow papers without PDFs');
  node('require-pdf-1').checked=true;node('require-pdf-1').onchange();
  assert.equal(Number(node('prefilter-included').textContent),2);
  node('require-pdf').checked=false;node('require-pdf').onchange();
  assert.equal(node('require-pdf-1').checked,true,'Group checkboxes are independent');
  run('setPrefilterInputs({groups:[{requirePdf:true},{requirePdf:false}]});render()');
  assert.equal(node('require-pdf').checked,true,'Saved PDF conditions restore on workspace load');
  assert.equal(node('require-pdf-1').checked,false);
  run('state.starting=true;render()');
  assert.equal(node('require-pdf').disabled,true);assert.equal(node('require-pdf-1').disabled,true);
  run('state.starting=false;render()');
  node('reset-prefilter').onclick();
  assert.equal(node('require-pdf').checked,false);
  run('state.workspace=beforePdfWorkspace;setPrefilterInputs(appliedPrefilter());render()');

  const multiplePdfs=run(`paperPdfCell({openAccessPdf:null,pdfCandidates:[
    {url:'https://example.org/a.pdf?x=1&y=2',source:'otherLinks',inferred:false},
    {url:'https://arxiv.org/pdf/2501.12345',source:'arxivDoi',inferred:true},
    {url:'https://aclanthology.org/W04-1013.pdf',source:'acl',inferred:true}]})`);
  assert.match(multiplePdfs,/已有链接 · 已记录/);
  assert.match(multiplePdfs,/DOI → arXiv · 推导候选/);
  assert.match(multiplePdfs,/ACL · 推导候选/);
  assert.match(multiplePdfs,/其他 PDF（2）/);
  assert.match(multiplePdfs,/x=1&amp;y=2/);
  assert.equal(run('paperPdfCandidates({pdfCandidates:[{url:"javascript:alert(1)",source:"arxiv",inferred:true},null]}).length'),0);
  assert.match(run('paperPdfCell({pdfCandidates:[]})'),/未提供/);

  // Draft preview does not silently change AI scope; applying persists before AI is enabled.
  const initialWorkspace=JSON.parse(run('JSON.stringify(state.workspace)'));
  let prefilterPayload, prefilterRequests=0;
  context.fetch=async(path,options)=>{
    assert.match(path,/\/prefilter$/);prefilterRequests++;
    prefilterPayload=JSON.parse(options.body);
    return {ok:true,json:async()=>({...initialWorkspace,prefilter:prefilterPayload})};
  };
  node('min-citations').value='6';node('min-citations').oninput();
  assert.equal(Number(node('prefilter-included').textContent),0);
  assert.equal(Number(node('prefilter-excluded').textContent),6);
  assert.equal(run('filterCandidates().length'),6,'Draft conditions leave the applied AI scope intact');
  assert.equal(node('filter').disabled,true);
  await node('filter-form').onsubmit({preventDefault(){}});
  assert.equal(prefilterRequests,0,'Unapplied criteria cannot start AI');
  await node('prefilter-form').onsubmit({preventDefault(){}});
  assert.equal(prefilterPayload.groups[0].minCitations,6);
  assert.equal(run('filterCandidates().length'),0);
  assert.equal(run('state.workspace.papers.seed.imported'),true);
  node('min-citations').value='';node('min-citations').oninput();
  await node('prefilter-form').onsubmit({preventDefault(){}});
  assert.equal(run('filterCandidates().length'),6,'Unscored papers pass metadata-only default criteria');
  assert.equal(prefilterRequests,2);

  // The screening range auto-saves only scope and leaves unapplied groups intact.
  const beforeScopeWorkspace=JSON.parse(run('JSON.stringify(state.workspace)'));
  context.scopeWorkspace=JSON.parse(JSON.stringify(beforeScopeWorkspace));
  let scopePayload, scopeRequests=0;
  context.fetch=async(path,options)=>{
    scopeRequests++;scopePayload=JSON.parse(options.body);
    context.scopeWorkspace.prefilter={...context.scopeWorkspace.prefilter,...scopePayload};
    return {ok:true,json:async()=>JSON.parse(JSON.stringify(context.scopeWorkspace))};
  };
  node('min-citations').value='6';node('min-citations').oninput();
  node('screening-scope').value='imported';await node('screening-scope').onchange();
  assert.deepEqual(scopePayload,{screeningScope:'imported'});
  assert.equal(run('state.workspace.prefilter.groups[0].minCitations'),null,'Saving scope never applies the condition draft');
  assert.equal(node('min-citations').value,'6');
  assert.equal(run('filterCandidates().length'),1,'Imported papers have no discovery provenance requirement');
  assert.equal(run('rate(state.workspace.papers.seed)'),null,'Unscored imports have no AI score when included');
  assert.equal(run('lists().pending.some(p=>p.imported)'),true);
  assert.equal(node('prefilter-direction').disabled,true);
  node('reset-prefilter').onclick();
  assert.equal(node('screening-scope').value,'imported','Resetting conditions preserves the saved scope');
  assert.equal(run('exportPapers().length'),1,'Rule-only mode includes an unscored import');
  node('screening-scope').value='expanded';await node('screening-scope').onchange();
  assert.equal(run('filterCandidates().length'),6);
  context.fetch=async()=>({ok:false,json:async()=>({error:'scope test failure'})});
  node('min-citations').value='7';node('screening-scope').value='imported';
  await node('screening-scope').onchange();
  assert.equal(node('screening-scope').value,'expanded','Failed saves restore the persisted scope');
  assert.equal(node('min-citations').value,'7');
  assert.match(node('scope-status').textContent,/scope test failure/);
  assert.equal(run('state.savingScope'),false);
  context.beforeScopeWorkspace=beforeScopeWorkspace;
  run('state.workspace=beforeScopeWorkspace;state.scopeError="";setPrefilterInputs(state.workspace.prefilter);render()');
  node('relevance-threshold').value='0';
  assert.equal(scopeRequests,2);
  context.fetch=async(path,options)=>{
    prefilterPayload=JSON.parse(options.body);
    return {ok:true,json:async()=>({...beforeScopeWorkspace,prefilter:prefilterPayload})};
  };

  // Groups form a deduplicated OR union; inputs and validation stay local to each group.
  run(`
    const beforeGroupPapers=JSON.parse(JSON.stringify(state.workspace.papers));
    state.workspace.papers.yes.citationCount=8;
    state.workspace.papers.pending.date='2026-06-01';
  `);
  node('min-citations').value='5';node('date-to').value='2025-12-31';node('require-abstract').checked=true;
  node('min-citations').oninput();
  assert.equal(Number(node('prefilter-included').textContent),1);
  node('add-prefilter-group').onclick();
  assert.equal(Number(node('prefilter-included').textContent),6,'An unrestricted OR group includes all papers');
  assert.equal(node('allow-empty-date-1').checked,true);
  assert.equal(node('require-abstract-1').checked,false);
  node('min-citations-1').value='0';node('date-from-1').value='2026-01-01';node('allow-empty-date-1').checked=false;
  node('min-citations-1').oninput();
  assert.equal(Number(node('prefilter-included').textContent),2);
  assert.equal(node('complete-graph').disabled,true,'The OR preview remains a draft');
  assert.match(run('prefilterSummary(prefilterFilters())'),/条件组 1.*OR（或）.*条件组 2/);
  assert.match(run('prefilterReasons(state.workspace.papers.manual,prefilterFilters()).join(" ")'),/条件组 1.*条件组 2/);
  node('add-prefilter-group').onclick();node('min-citations-2').value='8';node('min-citations-2').oninput();
  assert.equal(Number(node('prefilter-included').textContent),2,'Overlapping OR branches never duplicate papers');
  node('min-citations-1').value='-1';node('min-citations-1').oninput();
  assert.match(node('prefilter-status').textContent,/条件组 2/);
  assert.equal(node('apply-prefilter').disabled,true);
  assert.equal(node('complete-graph').disabled,true);
  run('state.starting=true;render()');
  assert.equal(node('add-prefilter-group').disabled,true);
  assert.equal(node('remove-prefilter-group-1').disabled,true);
  node('add-prefilter-group').onclick();node('remove-prefilter-group-1').onclick();
  assert.equal(run('state.prefilterGroupIds.length'),3);
  run('state.starting=false;render()');
  node('remove-prefilter-group-1').onclick();
  assert.equal(run('state.prefilterGroupIds.length'),2,'Invalid groups can be removed');
  assert.equal(node('min-citations').value,'5','Editing groups preserves other input values');
  assert.equal(node('prefilter-group-label-2').textContent,'条件组 2 · 组内 AND');
  await node('prefilter-form').onsubmit({preventDefault(){}});
  assert.equal(prefilterPayload.groups.length,2);
  node('remove-prefilter-group-0').onclick();
  assert.equal(run('prefilterFilters().groups[0].minCitations'),8,'Deleting the first group leaves the remaining group functional');
  assert.equal(node('remove-prefilter-group-2').disabled,true);
  node('remove-prefilter-group-2').onclick();
  assert.equal(run('state.prefilterGroupIds.length'),1);
  node('reset-prefilter').onclick();
  assert.equal(run('state.prefilterGroupIds.length'),1);
  run('state.workspace.papers=beforeGroupPapers');
  await node('prefilter-form').onsubmit({preventDefault(){}});

  // Collected venues use the whole current scope; each group owns a persistent multi-selection.
  const beforeVenueWorkspace=JSON.parse(run('JSON.stringify(state.workspace)'));
  run(`
    state.workspace.papers.seed.venue='Imported Only';
    state.workspace.papers.yes.venue=' ICLR ';
    state.workspace.papers.yes.citationCount=0;
    state.workspace.papers.manual.venue='NeurIPS';
    state.workspace.papers.rejected.venue='ACL & <Workshop> "2026"';
    state.workspace.papers.pending.venue=null;
    state.workspace.papers.failed.venue='ICLR';
  `);
  const specialVenue='ACL & <Workshop> "2026"';
  let venueFetches=0;
  context.fetch=async()=>{venueFetches++;throw Error('Collection must stay local')};
  node('min-citations').value='999';node('min-citations').oninput();
  node('prefilter-search').value='nothing matches';node('collect-prefilter-venues').onclick();
  assert.equal(venueFetches,0);
  assert.deepEqual(JSON.parse(run('JSON.stringify(state.prefilterVenues)')),[specialVenue,'ICLR','Imported Only','NeurIPS']);
  assert.match(node('prefilter-venue-status').textContent,/6 篇.*4 个 venue.*1 篇未提供/);
  assert.equal(node('min-citations').value,'999','Collection never applies or resets condition drafts');
  node('prefilter-search').value='';node('reset-prefilter').onclick();
  node('venue-filter').open=true;node('venue-filter').ontoggle();
  assert.match(node('venue-options').innerHTML,/ACL &amp; &lt;Workshop&gt; &quot;2026&quot;/);
  assert.doesNotMatch(node('venue-options').innerHTML,/<Workshop>/);
  const chooseVenue=(id,venue,checked=true)=>node(id===0?'venue-options':'venue-options-'+id).onchange({target:{dataset:{venue},checked}});
  chooseVenue(0,'ICLR');chooseVenue(0,specialVenue);
  assert.equal(Number(node('prefilter-included').textContent),3);
  assert.equal(run('filterCandidates().length'),6,'Venue drafts leave the saved AI scope unchanged');
  assert.match(node('venue-summary').textContent,/已选 2 项/);
  assert.equal(node('filter').disabled,true);
  const beforeVenueSearch=run('JSON.stringify(prefilterFilters())');
  node('venue-search').value='neur';node('venue-search').oninput();
  assert.match(node('venue-options').innerHTML,/NeurIPS/);
  assert.doesNotMatch(node('venue-options').innerHTML,/data-venue="ICLR"/);
  assert.equal(run('JSON.stringify(prefilterFilters())'),beforeVenueSearch,'Searching options never clears hidden selections');
  let preventedVenueSubmit=false;node('venue-search').onkeydown({key:'Enter',preventDefault(){preventedVenueSubmit=true}});
  assert.equal(preventedVenueSubmit,true);
  node('venue-search').value='';node('venue-search').oninput();
  node('add-prefilter-group').onclick();chooseVenue(1,'NeurIPS');
  assert.equal(Number(node('prefilter-included').textContent),4);
  assert.deepEqual(JSON.parse(run('JSON.stringify(prefilterFilters().groups.map(g=>g.venues))')),[[specialVenue,'ICLR'],['NeurIPS']]);
  node('min-citations').value='1';node('min-citations').oninput();
  assert.equal(Number(node('prefilter-included').textContent),1,'Venue selection is AND with other items in the same group');
  node('min-citations').value='';node('min-citations').oninput();
  node('clear-venues').onclick();
  assert.equal(Number(node('prefilter-included').textContent),6,'An empty venue selection is unrestricted');
  chooseVenue(0,'ICLR');
  run('state.workspace.papers.yes.venue="ICML";state.workspace.papers.failed.venue="ICML"');
  node('collect-prefilter-venues').onclick();
  assert.equal(run('state.prefilterVenues.includes("ICLR")'),false);
  assert.equal(run('prefilterFilters().groups[0].venues[0]'),'ICLR');
  assert.match(node('venue-options').innerHTML,/ICLR.*当前范围未收集到/,'Refreshing options preserves selected values missing from the new pool');
  context.fetch=async(path,options)=>{
    const workspace=JSON.parse(run('JSON.stringify(state.workspace)')), payload=JSON.parse(options.body);
    return {ok:true,json:async()=>({...workspace,prefilter:payload.groups?payload:{...workspace.prefilter,...payload}})};
  };
  node('screening-scope').value='imported';await node('screening-scope').onchange();
  assert.equal(run('state.prefilterVenues.includes("Imported Only")'),true);
  assert.equal(run('prefilterFilters().groups[0].venues[0]'),'ICLR');
  await node('prefilter-form').onsubmit({preventDefault(){}});
  assert.deepEqual(JSON.parse(run('JSON.stringify(state.workspace.prefilter.groups.map(g=>g.venues))')),[['ICLR'],['NeurIPS']]);
  run('state.starting=true;render()');
  assert.equal(node('collect-prefilter-venues').disabled,true);
  assert.equal(node('venue-controls').disabled,true);
  node('clear-venues').onclick();chooseVenue(0,'ICLR',false);
  assert.equal(run('prefilterFilters().groups[0].venues[0]'),'ICLR');
  context.beforeVenueWorkspace=beforeVenueWorkspace;
  run('state.starting=false;state.workspace=beforeVenueWorkspace;state.prefilterVenues=[];state.prefilterVenueCollection=null;setPrefilterInputs(state.workspace.prefilter);render()');

  const input=Buffer.from('\ufefftitle\nAlpha','utf16le');
  context.csvBuffer=Uint8Array.from(input).buffer;
  assert.equal(run('decodeCSV(csvBuffer)').replace(/^\ufeff/,''),'title\nAlpha');
  node('title-search').value='does not match';run('renderLibrary()');
  assert.equal(run('exportPapers().length'),6,'Local search must never alter export selection');
  node('title-search').value='';

  // Metadata filters are combined, include boundaries, and do not alter AI scores.
  run(`
    const originalPaperSet=state.workspace.papers;
    const beforeMetadata=state.workspace.prefilter;
    state.workspace.papers={
      seed:{...seed,citationCount:5,date:'2025-01-02'},
      yes:{...originalPaperSet.yes,citationCount:5,date:''},
      emptyAbstract:{...seed,paperId:'emptyAbstract',citationCount:5,abstract:' \\n '},
      unknownCount:{...seed,paperId:'unknownCount',citationCount:null},
      lowCount:{...seed,paperId:'lowCount',citationCount:4},
      oldDate:{...seed,paperId:'oldDate',citationCount:5,date:'2024-12-31'}};
    Object.values(state.workspace.papers).filter(p=>p.imported).forEach(p=>p.assessment={relevant:true});
  `);
  node('min-citations').value='5';node('date-from').value='2025-01-02';node('date-to').value='2025-01-02';
  node('require-abstract').checked=true;node('require-abstract').onchange();
  assert.equal(node('complete-graph').disabled,true,'Draft filters cannot be used by rule-only export');
  run('state.workspace.prefilter=prefilterFilters();render()');
  assert.deepEqual(JSON.parse(run('JSON.stringify(exportPapers().map(p=>p.paperId))')),['seed','yes']);
  node('allow-empty-date').checked=false;node('allow-empty-date').onchange();
  run('state.workspace.prefilter=prefilterFilters();render()');
  assert.equal(run('exportPapers().length'),1);
  node('date-to').value='2025-01-01';node('date-to').oninput();
  assert.equal(node('complete-graph').disabled,true);
  assert.match(node('export-filter-status').textContent,/开始日期不能晚于结束日期/);
  run('state.workspace.papers=originalPaperSet;state.workspace.prefilter=beforeMetadata;setPrefilterInputs(beforeMetadata);render()');
  assert.equal(run('exportPapers().length'),6);
  assert.match(run('exportFilterSummary({filterLevel:"prefilter"})'),/最少引用量 不限.*允许空日期.*摘要不限/);

  context.testTask={status:'running',progress:{started:100,done:2,total:10,unit:'篇'}};
  assert.match(run('meterText(testTask,200).text'),/20%.*预计剩余 6分 40秒/);
  context.testTask.progress.retryUntil=210;
  assert.match(run('meterText(testTask,200).text'),/限流等待 10秒/);
  context.testTask.status='cancelled';context.testTask.progress.finished=150;
  assert.match(run('meterText(testTask,200).text'),/已用 50秒.*已取消/);
  assert.doesNotMatch(run('meterText(testTask,200).text'),/100%/);

  run(`
    const tasksBeforeImportProgress=state.tasks;
    const importProgress={id:'csv',workspaceId:state.workspace.id,kind:'import',status:'running',
      message:'HTTP 429，等待后重试',progress:{started:100,done:0,total:448,saved:150,phase:'metadata',retryUntil:210}};
    state.tasks=[importProgress];
    renderTasks();
  `);
  assert.match(node('import-task').innerHTML,/<strong>补齐论文信息<\/strong>.*HTTP 429/);
  assert.match(run('meterText(importProgress,200).text'),/已保存 150\/448 篇 · 33.5%.*限流等待 10秒/);
  run(`
    Object.assign(importProgress.progress,{saved:448,phase:'authors',retryUntil:0});
    renderTasks();
  `);
  assert.match(node('import-task').innerHTML,/<strong>查询作者被引量<\/strong>/);
  assert.equal(node('import-bar').value,100);
  assert.match(node('import-meter').textContent,/已保存 448\/448 篇/);
  const lookup = context.document.getElementById;
  context.document.getElementById = id => ['import-bar','import-meter'].includes(id) ? null : lookup(id);
  try { assert.doesNotThrow(() => run('paintMeters()')); }
  finally { context.document.getElementById = lookup; }
  run('state.tasks=tasksBeforeImportProgress');

  context.testTask={status:'completed',progress:{started:100,done:0,total:0}};
  assert.equal(run('meterText(testTask,200).value'),100,'Empty discovery still completes');
  assert.equal(run('typeof metadataReport'),'undefined','Removed supplemental report must not remain');
  run(`
    const savedTasks=state.tasks;
    state.tasks=[{id:'discovery',kind:'discover',created:1,status:'completed',message:'引用搜索完成',warnings:[],
      progress:{started:100,done:1,total:1},stats:{discovery:{discovered:2,missingMetadata:1}}}];
    renderTasks();
  `);
  assert.doesNotMatch(node('discover-task').innerHTML,/元数据补查|获得新数据|metadata-report/);
  assert.doesNotMatch(node('discover-meter').textContent,/阶段/);
  run('state.tasks=savedTasks');
  context.testTask={status:'completed',stats:{graph:{strict:false,requests:0,elapsedSeconds:0,checkedPapers:0,papersWithNewEdges:0,newInternalEdges:0,skippedDirections:2}}};
  assert.match(run('graphReport(testTask)'),/默认批量模式/);
  assert.match(run('graphReport(testTask)'),/跳过自动分页 2 个引用方向/);
  assert.match(run('graphReport(testTask)'),/新增清单内引用边 <b>0 条/);
  context.testTask.stats.graph={strict:true,requests:3,elapsedSeconds:12.345,checkedPapers:2,papersWithNewEdges:2,newInternalEdges:1,skippedDirections:0};
  assert.match(run('graphReport(testTask)'),/严格分页补全/);
  assert.match(run('graphReport(testTask)'),/12.35 秒/);
  assert.match(run('graphReport(testTask)'),/获得新边的论文 <b>2 篇/);
  assert.equal(run('graphReport({status:"completed"})'),'');

  // Verify the actual filter submission payload and duplicate-start guard.
  run(`setResearchQuestionInputs({researchQuestion:{title:'本地 <标签>',summary:'Question',inclusionCriteria:'必须支持跨任务记忆',nonCoreCriteria:'不要求开源',boundaryPrinciples:'仅单任务上下文不纳入'}})`);
  assert.equal(node('filter-title').value,'本地 <标签>');
  assert.equal(node('filter-inclusion').value,'必须支持跨任务记忆');
  assert.equal(run("researchQuestionTitle({researchQuestion:{title:'本地 <标签>',summary:'Question'}})"),'本地 <标签>');
  assert.match(run("researchQuestionDetails({researchQuestion:{summary:'<script> & Q',inclusionCriteria:'条件'}})"),/&lt;script&gt; &amp; Q/);
  assert.doesNotMatch(run("researchQuestionDetails({researchQuestion:{title:'LOCAL_LABEL',summary:'Q'}})"),/LOCAL_LABEL/);
  assert.equal(run("researchQuestionTitle({query:'旧版研究问题'})"),'旧版研究问题');
  assert.match(run("researchQuestionDetails({query:'旧版 <要求>'})"),/旧版 &lt;要求&gt;/);
  run(`setResearchQuestionInputs({query:'旧版研究问题'})`);
  assert.equal(node('filter-query').value,'旧版研究问题');
  assert.equal(node('filter-title').value,'');
  assert.equal(node('filter-inclusion').value,'');
  assert.equal(node('filter-non-core').value,'');
  assert.equal(node('filter-boundaries').value,'');
  node('filter-title').value=' 本地标签 ';node('filter-inclusion').value=' 必须支持跨任务记忆 ';
  node('filter-non-core').value=' 不要求开源 ';node('filter-boundaries').value=' 仅单任务上下文不纳入 ';
  let submitted,resolveStart,calls=0;
  context.fetch=async(path,options)=>{
    calls++;
    if(path.endsWith('/filter')){submitted=JSON.parse(options.body);return new Promise(resolve=>{resolveStart=resolve});}
    throw Error('Unexpected path '+path);
  };
  node('filter-query').value='Question';node('model').value='gpt-6-luna';node('effort').value='high';node('concurrency').value='4';node('judgments').value='3';
  const pending=node('filter-form').onsubmit({preventDefault(){}});
  assert.equal(calls,1);
  assert.equal(node('delete-workspace').disabled,true,'A pending task start must prevent workspace deletion');
  for(const id of ['filter-title','filter-query','filter-inclusion','filter-non-core','filter-boundaries'])assert.equal(node(id).disabled,true,'Research question fields are frozen during task start');
  await node('filter-form').onsubmit({preventDefault(){}});
  assert.equal(calls,1);
  assert.deepEqual(submitted,{researchQuestion:{title:'本地标签',summary:'Question',inclusionCriteria:'必须支持跨任务记忆',nonCoreCriteria:'不要求开源',boundaryPrinciples:'仅单任务上下文不纳入'},model:'gpt-6-luna',effort:'high',concurrency:4,judgmentsPerPaper:3});
  // Switching workspace while a start is pending must not attach the old task.
  run("state.version++;state.workspace={...state.workspace,id:'new-workspace'}");
  resolveStart({ok:true,json:async()=>({id:'old',kind:'filter',created:1,status:'running',progress:{done:0,total:10}})});
  await pending;
  assert.equal(run('state.workspace.id'),'new-workspace');
  assert.equal(run('state.tasks.length'),0);
  run('state.starting=false');

  // A failed start restores controls; invalid judgment counts never reach the API.
  context.fetch=async()=>({ok:false,json:async()=>({error:'test failure'})});
  await run("runAction('export')");
  assert.equal(run('state.starting'),false);
  assert.equal(node('complete-graph').disabled,false);
  assert.equal(node('notice').textContent,'test failure');
  let exportPayload;
  context.fetch=async(path,options)=>{exportPayload=JSON.parse(options.body);return {ok:false,json:async()=>({error:'test failure'})};};
  node('filter-level').value='none';node('include-discovered').checked=false;
  node('relevance-threshold').value='';node('min-citations').value='-1';
  node('filter-level').onchange();
  assert.equal(node('complete-graph').disabled,false,'Optional invalid filters and threshold cannot block imported-only tasks');
  node('strict-pagination').checked=true;await node('complete-graph').onclick();
  assert.deepEqual(exportPayload,{filterLevel:'none',forceIncludeImported:false,includeDiscovered:false,strictPagination:true,refreshMetadata:false});
  run('state.inspection={taskId:"imports-only",workspaceId:state.workspace.id,params:inspectionParams(),papers:[],edges:[],finalizedAt:1};render()');
  assert.equal(node('export').disabled,false);
  await node('export').onclick();
  assert.deepEqual(exportPayload,{inspectionId:'imports-only'});
  node('min-citations').value='';
  node('filter-level').value='ai';node('filter-level').onchange();
  assert.equal(node('complete-graph').disabled,true,'AI mode requires an identified task');
  node('force-include-imported').checked=true;node('include-discovered').checked=true;
  run('state.tasks.push({id:"task-1",kind:"filter",status:"completed",params:{researchQuestion:{title:"示例"}},progress:{}});selectScores("task-1");state.scorePreview={taskId:"task-1",scores:{yes:1/3,manual:0,rejected:1}};render()');
  assert.equal(node('export').disabled,true,'An imported-only graph cannot stand in for a screened graph');
  node('strict-pagination').checked=false;node('relevance-threshold').value='0.5';await node('complete-graph').onclick();
  assert.deepEqual(exportPayload,{filterLevel:'ai',forceIncludeImported:true,includeDiscovered:true,filterTaskId:'task-1',strictPagination:false,refreshMetadata:false,relevanceThreshold:0.5});
  assert.equal(run('exportPapers().length'),2);
  assert.equal(run('lists().scored.length'),3,'Threshold changes do not classify or alter AI scores');
  node('relevance-threshold').value=String(1/3);node('relevance-threshold').oninput();
  assert.equal(run('exportPapers().length'),2,'A score equal to the threshold is excluded');
  node('relevance-threshold').value='1';node('relevance-threshold').oninput();
  assert.equal(run('exportPapers().length'),1,'Forced imports bypass the selected score');
  assert.equal(node('complete-graph').disabled,false);
  node('min-citations').value='2';node('date-from').value='2025-01-01';node('date-to').value='2025-12-31';
  node('allow-empty-date').checked=false;node('require-abstract').checked=true;
  run('state.workspace.prefilter=prefilterFilters();render()');
  await node('complete-graph').onclick();
  assert.deepEqual(exportPayload,{filterLevel:'ai',forceIncludeImported:true,includeDiscovered:true,filterTaskId:'task-1',strictPagination:false,refreshMetadata:false,relevanceThreshold:1});
  node('min-citations').value='';node('date-from').value='';node('date-to').value='';
  node('allow-empty-date').checked=true;node('require-abstract').checked=false;
  run('state.workspace.prefilter=prefilterFilters();render()');
  node('refresh-export-metadata').checked=true;
  await node('complete-graph').onclick();
  assert.equal(exportPayload.refreshMetadata,true);
  node('refresh-export-metadata').checked=false;
  // ZIP requests carry only the selected, workspace-owned inspection ID.
  run('state.inspection={taskId:"graph-one",workspaceId:state.workspace.id,params:inspectionParams(),papers:[],edges:[],finalizedAt:1};render()');
  assert.equal(node('export').disabled,false);
  await node('export').onclick();
  assert.deepEqual(exportPayload,{inspectionId:'graph-one'});
  node('strict-pagination').checked=true;run('render()');
  assert.equal(node('export').disabled,true,'A changed option requires another graph preparation');
  assert.match(node('inspection-status').textContent,/条件与图中快照不同/);
  let blockedExportCalls=0;context.fetch=async()=>{blockedExportCalls++;throw Error('unexpected export');};
  await node('export').onclick();assert.equal(blockedExportCalls,0);
  node('strict-pagination').checked=false;run('state.inspection=null;render()');
  context.fetch=async(path,options)=>{exportPayload=JSON.parse(options.body);return {ok:false,json:async()=>({error:'test failure'})};};
  await node('discover').onclick();
  assert.deepEqual(exportPayload,{});
  assert.doesNotMatch(run("paperCard({...seed,fieldQueries:{abstract:{status:'unavailable',queriedAt:1,expiresAt:2}}})"),/字段查询状态|已过期/);
  let invalidCalls=0;context.fetch=async()=>{invalidCalls++;throw Error('not expected')};
  for(const value of ['', '-0.1', '1.1', 'NaN', 'Infinity']){
    node('relevance-threshold').value=value;node('relevance-threshold').oninput();
    assert.equal(node('complete-graph').disabled,true);await node('complete-graph').onclick();
  }
  node('relevance-threshold').value='0';node('relevance-threshold').oninput();
  node('filter-level').value='prefilter';node('filter-level').onchange();
  for(const [id,value] of [['min-citations','-1'],['min-citations','1.5'],['min-last-author-citations','-1'],['min-last-author-citations','1.5'],['min-last-author-citations','9007199254740992'],['date-from','2025-02-30'],['date-to','20250101']]){
    node(id).value=value;node(id).oninput();
    assert.equal(node('complete-graph').disabled,true);await node('complete-graph').onclick();node(id).value='';
  }
  node('date-from').value='2026-01-01';node('date-to').value='2025-01-01';node('date-to').oninput();
  await node('complete-graph').onclick();
  node('date-from').value='';node('date-to').value='';run('render()');
  node('judgments').value='17';await node('filter-form').onsubmit({preventDefault(){}});
  assert.equal(invalidCalls,0);
  node('judgments').value='3';
  for(const [id,value] of [['filter-query','  '],['filter-title','  '],['filter-title','x'.repeat(201)],['filter-inclusion','x'.repeat(20000)]]){
    const previous=node(id).value;node(id).value=value;
    await node('filter-form').onsubmit({preventDefault(){}});
    assert.equal(invalidCalls,0,'Invalid research questions never reach the API');node(id).value=previous;
  }

  node('min-last-author-citations').value='100';node('min-last-author-citations').oninput();
  run('state.workspace.prefilter=prefilterFilters();render()');
  assert.match(node('export-count').textContent,/1 篇论文.*5 篇末位作者引用量未知/);
  assert.equal(node('complete-graph').disabled,false,'Unknown authors must be queried by export, not block it');
  run("state.workspace.papers.seed.lastAuthor={authorId:'1',citationCount:100};state.workspace.papers.yes.lastAuthor={authorId:'2',citationCount:99}");
  run('render()');assert.equal(run('exportPapers().length'),1);
  assert.match(node('export-count').textContent,/1 篇论文.*4 篇末位作者引用量未知/);
  await node('complete-graph').onclick();
  assert.equal(invalidCalls,1);
  node('min-last-author-citations').value='0';
  run('state.workspace.prefilter=prefilterFilters();render()');
  assert.equal(run('exportPapers().length'),2,'Zero includes a known count but excludes unknown counts');
  assert.match(run('exportFilterSummary({filterLevel:"prefilter",minLastAuthorCitations:0})'),/末位作者最少累计引用量 0/);
  assert.equal(run('authorReport({})'),'');
  run('setPrefilterInputs({screeningScope:"expanded",groups:[{minLastAuthorCitations:100},{}]});state.workspace.prefilter=prefilterFilters();render()');
  assert.match(node('export-count').textContent,/6 篇论文.*0 篇末位作者引用量未知/,'Passing another OR branch needs no author lookup');
  const workspaceSnapshot=JSON.parse(run('JSON.stringify(state.workspace)'));
  context.fetch=async path=>({ok:true,json:async()=>path.startsWith('/api/tasks?')?
    [{id:'persisted',kind:'export',status:'completed',params:{filterLevel:'prefilter',minLastAuthorCitations:100,strictPagination:true,paperIds:['seed']},progress:{started:1,finished:2,done:1,total:1}}]:workspaceSnapshot});
  await run("openWorkspace(state.workspace.id)");
  assert.equal(node('min-last-author-citations').value,'100');
  assert.match(node('last-export-filters').textContent,/末位作者最少累计引用量 100/);
  assert.equal(run('JSON.stringify(prefilterFilters())===JSON.stringify(appliedPrefilter())'),true);
  delete workspaceSnapshot.prefilter;
  context.fetch=async path=>({ok:true,json:async()=>path.startsWith('/api/tasks?')?[]:workspaceSnapshot});
  await run("openWorkspace(state.workspace.id)");
  assert.equal(node('min-last-author-citations').value,'');
  let resolveScores;
  context.fetch=async()=>new Promise(resolve=>{resolveScores=resolve;});
  const oldScores=run('selectScores("old");loadScores()');
  run('selectScores("new")');
  resolveScores({ok:true,json:async()=>({taskId:'old',workspaceId:workspaceSnapshot.id,scores:{seed:1}})});
  await oldScores;
  assert.equal(run('state.scorePreview'),null,'Late responses cannot replace another title’s scores');
  let resolveGraph;
  const graphWorkspace=run('state.workspace.id');
  context.fetch=async()=>new Promise(resolve=>{resolveGraph=resolve;});
  const oldGraph=run('loadInspection("old-graph")');
  run('state.version++;state.workspace={...state.workspace,id:"switched"};state.inspection=null;state.inspectionLoading=null');
  resolveGraph({ok:true,json:async()=>({taskId:'old-graph',workspaceId:graphWorkspace,params:{},papers:[],edges:[]})});
  await oldGraph;assert.equal(run('state.inspection'),null,'Late graph responses never restore a switched workspace');
  run('state.workspace.id="new-workspace"');

  // Deletion requires confirmation, rejects duplicate submissions, and preserves data on failure.
  let deleteCalls=0, rejectDelete;
  const deletingId=run('state.workspace.id');
  context.fetch=async path=>{
    if(path.endsWith('/delete')){deleteCalls++;return new Promise(resolve=>{rejectDelete=resolve});}
    return {ok:true,json:async()=>path.startsWith('/api/tasks?')?[]:workspaceSnapshot};
  };
  node('delete-workspace').onclick();
  assert.equal(node('delete-workspace-dialog').open,true);
  node('cancel-delete-workspace').onclick();
  assert.equal(deleteCalls,0);
  assert.equal(node('delete-workspace-dialog').open,false);
  node('delete-workspace').onclick();
  const deleting=node('delete-workspace-form').onsubmit({preventDefault(){}});
  await node('delete-workspace-form').onsubmit({preventDefault(){}});
  assert.equal(deleteCalls,1);
  assert.equal(node('workspace-select').disabled,true);
  rejectDelete({ok:false,json:async()=>({error:'Cannot delete'})});
  await deleting;
  assert.equal(run('state.workspace.id'),deletingId);
  assert.equal(run('state.deletingWorkspace'),false);
  assert.match(node('delete-workspace-error').textContent,/Cannot delete/);
  node('cancel-delete-workspace').onclick();

  let releaseList;
  context.fetch=async()=>new Promise(resolve=>{releaseList=resolve});
  const oldList=run('loadWorkspaces()');
  run('state.version++');node('workspace-select').innerHTML='Current list';
  releaseList({ok:true,json:async()=>[{id:'deleted',name:'Deleted',imported:0}]});
  await oldList;
  assert.equal(node('workspace-select').innerHTML,'Current list','A pre-deletion response must not restore deleted options');

  // Changing a pending row edits/retries the same row, not a duplicate import.
  run("state.workspace.imports=[{id:'pending-row',status:'not_found',input:{title:'Old'},candidates:[]}]");
  let actions=[];
  context.FormData=class{get(key){return key==='title'?'Fixed':'known-id'}};
  context.api=async(path,body)=>{actions.push({path,body});return stateWorkspace;};
  const stateWorkspace=JSON.parse(run('JSON.stringify(state.workspace)'));
  context.refreshWorkspace=async()=>{};context.runAction=async(kind,body)=>{actions.push({kind,body})};
  await handlers.submit({target:{closest:()=>({dataset:{fixRow:'pending-row'}})},preventDefault(){}});
  assert.equal(actions.length,2);
  assert.deepEqual(JSON.parse(JSON.stringify(actions[1])),{kind:'import',body:{rowIds:['pending-row']}});
  console.log('V3 frontend score lists, strict export thresholds, metadata filters and validation, legacy override exclusion, vote rates, ETA, encodings, escaping, payload, cancellation guards and import-row retry checks passed');
})().catch(error=>{console.error(error);process.exitCode=1});

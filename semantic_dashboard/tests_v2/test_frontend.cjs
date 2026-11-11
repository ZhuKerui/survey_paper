const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const nodes=new Map(),handlers={};
function node(id){
  if(!nodes.has(id))nodes.set(id,{value:'',textContent:'',innerHTML:'',hidden:false,disabled:false,checked:false,files:[],dataset:{},
    classList:{toggle(){}},setAttribute(){},scrollIntoView(){},showModal(){this.open=true},close(){this.open=false}});
  return nodes.get(id);
}
const context=vm.createContext({document:{getElementById:node,querySelectorAll:()=>[],addEventListener:(name,fn)=>{handlers[name]=fn},createElement:()=>({click(){}})},
  URL,Map,Set,TextDecoder,Uint8Array,FormData,setTimeout:()=>{},clearTimeout:()=>{},console,
  localStorage:{setItem(){},getItem(){return null}},fetch:async()=>({ok:true,json:async()=>({})})});
const source=fs.readFileSync(__dirname+'/../static_v2/app.js','utf8').replace(/\ninitialize\(\);\s*$/,'\n');
vm.runInContext(source,context);
const run=code=>vm.runInContext(code,context);
(async()=>{
  run(`
    const seed={paperId:'seed',title:'Seed',label:'Seed',url:'https://example.org/seed',abstract:'Seed abstract',citationCount:0,date:'2025-01-02',imported:true,relevance:1,assessment:null,metadataMissing:[],sources:[],references:null,citations:null,coverage:{}};
    const discovered=(id,assessment)=>({...seed,paperId:id,title:id,label:id,imported:false,assessment,sources:[{paperId:'seed',kind:'references'}]});
    state.workspace={id:'workspace',importedIds:['seed'],imports:[{id:'row',status:'resolved',input:{title:'Seed'},candidates:[]}],papers:{seed,
      yes:discovered('yes',{relevant:true,votes:{relevant:1,valid:3,failed:1},reason:'Yes'}),
      manual:discovered('manual',{relevant:false,reviewAccepted:true,votes:{relevant:0,valid:3,failed:0},reason:'No'}),
      rejected:discovered('rejected',{relevant:true,reviewAccepted:false,reason:'Yes'}),
      pending:discovered('pending',null),failed:discovered('failed',{relevant:null,error:true,reason:'Offline',votes:{relevant:0,valid:0,failed:3}})}};
  `);
  node('filter-direction').value='all';run('render()');
  assert.equal(run('lists().passed.length'),3);
  assert.equal(run('lists().rejected.length'),1);
  assert.equal(run('lists().failed.length'),1);
  assert.equal(run('lists().pending.length'),1);
  assert.equal(run('rate(seed)'),1);
  assert.equal(run("rate(state.workspace.papers.manual)"),0);
  assert.match(node('papers').innerHTML,/相关率 100%/);
  assert.match(node('papers').innerHTML,/相关率 33.3%/);
  assert.match(node('papers').innerHTML,/相关率 0%/);
  assert.doesNotMatch(run('paperCard(seed)'),/data-review=/);
  assert.equal(run('filterCandidates().some(p=>p.imported)'),false);
  assert.equal(node('export').disabled,false,'Originals are exportable without prior AI/discovery');
  assert.equal(node('export-count').textContent,'3 篇论文（含用户导入）');
  assert.match(run("paperCard({...seed,title:'<img src=x onerror=alert(1)>',url:'javascript:alert(1)'})"),/&lt;img/);
  assert.doesNotMatch(run("paperCard({...seed,url:'javascript:alert(1)'})"),/href="javascript:/);

  const input=Buffer.from('\ufefftitle\nAlpha','utf16le');
  context.csvBuffer=Uint8Array.from(input).buffer;
  assert.equal(run('decodeCSV(csvBuffer)').replace(/^\ufeff/,''),'title\nAlpha');
  node('title-search').value='does not match';run('renderLibrary()');
  assert.equal(run('lists().passed.length'),3,'Local search must never alter export selection');
  node('title-search').value='';

  context.testTask={status:'running',progress:{started:100,done:2,total:10,unit:'篇'}};
  assert.match(run('meterText(testTask,200).text'),/20%.*预计剩余 6分 40秒/);
  context.testTask.progress.retryUntil=210;
  assert.match(run('meterText(testTask,200).text'),/限流等待 10秒/);
  context.testTask.status='cancelled';context.testTask.progress.finished=150;
  assert.match(run('meterText(testTask,200).text'),/已用 50秒.*已取消/);
  assert.doesNotMatch(run('meterText(testTask,200).text'),/100%/);

  context.testTask={status:'running',progress:{started:100,phaseStarted:190,phaseInitialDone:0,phase:'补齐元数据',phaseIndex:2,phaseCount:2,done:2,total:10,unit:'篇'}};
  assert.match(run('meterText(testTask,200).text'),/阶段 2\/2 · 补齐元数据.*预计剩余 40秒/);
  context.testTask.progress.phase='搜索引用';context.testTask.progress.phaseIndex=1;
  assert.match(run('meterText(testTask,200).text'),/阶段 1\/2 · 搜索引用/);
  context.testTask.progress.phaseInitialDone=2;
  assert.match(run('meterText(testTask,200).text'),/正在估算/,'A resumed stage needs new work before estimating ETA');
  context.testTask={status:'completed',stats:{metadata:{discovered:10,skippedComplete:6,candidates:4,checked:4,improved:1,unchanged:3,remainingMissing:3,filledByField:{title:0,url:0,abstract:1,citationCount:0,date:1}}}};
  assert.match(run('metadataReport(testTask)'),/1 篇获得新数据/);
  assert.match(run('metadataReport(testTask)'),/3 篇未获得新数据/);
  assert.match(run('metadataReport(testTask)'),/摘要 1 篇.*论文日期 1 篇/);
  context.testTask.stats.metadata.improved=0;
  assert.match(run('metadataReport(testTask)'),/0 篇获得新数据/);
  context.testTask={status:'completed',progress:{started:100,done:0,total:0,phase:'补齐元数据',phaseIndex:2,phaseCount:2}};
  assert.equal(run('meterText(testTask,200).value'),100,'No supplemental requests still finishes at 100%');
  assert.equal(run("metadataReport({kind:'discover',status:'completed'})"),'','Old tasks remain readable');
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
  let submitted,resolveStart,calls=0;
  context.fetch=async(path,options)=>{
    calls++;
    if(path.endsWith('/filter')){submitted=JSON.parse(options.body);return new Promise(resolve=>{resolveStart=resolve});}
    throw Error('Unexpected path '+path);
  };
  node('filter-query').value='Question';node('model').value='gpt-6-luna';node('effort').value='high';node('concurrency').value='4';node('judgments').value='3';
  const pending=node('filter-form').onsubmit({preventDefault(){}});
  assert.equal(calls,1);
  await node('filter-form').onsubmit({preventDefault(){}});
  assert.equal(calls,1);
  assert.deepEqual(submitted,{query:'Question',model:'gpt-6-luna',effort:'high',concurrency:4,judgmentsPerPaper:3,sourceId:'',direction:'all'});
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
  assert.equal(node('export').disabled,false);
  assert.equal(node('notice').textContent,'test failure');
  let exportPayload;
  context.fetch=async(path,options)=>{exportPayload=JSON.parse(options.body);return {ok:false,json:async()=>({error:'test failure'})};};
  node('strict-pagination').checked=true;await node('export').onclick();
  assert.deepEqual(exportPayload,{strictPagination:true});
  node('strict-pagination').checked=false;await node('export').onclick();
  assert.deepEqual(exportPayload,{strictPagination:false});
  let invalidCalls=0;context.fetch=async()=>{invalidCalls++;throw Error('not expected')};
  node('judgments').value='17';await node('filter-form').onsubmit({preventDefault(){}});
  assert.equal(invalidCalls,0);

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
  console.log('V2 frontend selection, original protection, vote rates, ETA, encodings, escaping, payload, cancellation guards and import-row retry checks passed');
})().catch(error=>{console.error(error);process.exitCode=1});

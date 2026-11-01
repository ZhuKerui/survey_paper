// State regression checks without external packages or browser dependencies.
const fs = require('node:fs');
const vm = require('node:vm');
const assert = require('node:assert/strict');
const nodes = new Map();
function node(id) {
  if (!nodes.has(id)) nodes.set(id, {value:'',textContent:'',innerHTML:'',hidden:false,disabled:false,checked:true,querySelector(){return node('submit')},scrollIntoView(){},click(){return this.onclick?.()}});
  return nodes.get(id);
}
const context = vm.createContext({
  document:{getElementById:node,querySelectorAll:()=>[]},
  fetch:async()=>({ok:true,json:async()=>({openai:true,semanticScholar:true})}),
  URL, URLSearchParams, Blob, Map, TextDecoder, Uint8Array, AbortController, setTimeout:()=>{}, console,
});
vm.runInContext(fs.readFileSync(__dirname+'/static/app.js','utf8'),context);
const evaluate = code => vm.runInContext(code, context);
(async()=>{
  await evaluate('search()');
  assert.equal(evaluate('state.searching'),false,'Empty search must release search guard');
  evaluate("state.job='new'; state.results=[{paper:{paperId:'new',title:'New'}}]");
  await evaluate("poll('old')");
  assert.equal(evaluate('state.results[0].paper.paperId'),'new','Stale polling must not overwrite current results');
  evaluate("state.seed={paperId:'seed',title:'Seed'};state.references=[];state.citations=[];state.tab='filtered';state.results=[{paper:{paperId:'null-title',title:null},relevant:true}]");
  evaluate('render()');
  assert.match(node('papers').innerHTML,/article/,'Null title must not crash result rendering');
  // A failed start must restore the button so that users can retry.
  context.fetch=async()=>({ok:false,json:async()=>({error:'test failure'})});
  node('scope').value='seed';node('model').value='gpt-6-luna';node('query').value='Q';
  await node('filter').onclick();
  assert.equal(node('filter').disabled,false);
  assert.equal(node('notice').textContent,'test failure');
  // Changing target paper clears old verdicts and detaches the previous poller.
  context.fetch=async()=>({ok:true,json:async()=>({data:[]})});
  evaluate("state.search=[{paperId:'other',title:'Other'}];state.results=[{paper:{paperId:'old'}}];state.job='old';state.resultQuery='old query'");
  await node('search-results').onclick({target:{closest:()=>({dataset:{seed:'0'}})}});
  assert.equal(evaluate('state.seed.paperId'),'other');
  assert.equal(evaluate('state.results.length'),0);
  assert.equal(evaluate('state.job'),null);
  assert.equal(evaluate('state.resultQuery'),'');
  console.log('5 existing frontend state regression checks passed');

  // Source views must stay isolated; the merged view deduplicates across both directions.
  evaluate(`
    const shared={paperId:'shared',title:'Shared'};
    const aOnly={paperId:'a-only',title:'A reference / B citation'};
    const bOnly={paperId:'b-only',title:'B reference'};
    state.batch={id:'batch',filename:'papers.csv',status:'completed',sources:[
      {id:'1',row:2,label:'A',title:'Alpha',url:'',paper:{paperId:'a',title:'Alpha'},references:[shared,aOnly],citations:[],next:{references:null,citations:null},errors:{},candidates:[]},
      {id:'2',row:3,label:'B',title:'Beta',url:'',paper:{paperId:'b',title:'Beta'},references:[shared,bOnly],citations:[aOnly],next:{references:null,citations:null},errors:{},candidates:[]}
    ]};
    state.sourceId='1';state.browse='source';state.tab='references';render();
  `);
  assert.equal(evaluate('collection().references.length'),2);
  assert.doesNotMatch(node('papers').innerHTML,/B reference<\/a>/);
  assert.equal(evaluate("scopePapers('all').length"),3);
  evaluate("state.browse='merged';render()");
  assert.equal(evaluate('collection().references.length'),3);
  assert.equal(evaluate('collection().related.length'),3,'References and citations share one deduplicated union');
  assert.equal(evaluate("scopePapers('related').length"),3);
  assert.equal(evaluate("scopePapers('all').length"),5);
  assert.match(node('papers').innerHTML,/A · 参考文献；B · 参考文献/);
  assert.match(node('papers').innerHTML,/A · 参考文献；B · 引用本文/);

  // Verify the actual AI request payload for each browsing mode.
  let submitted;
  context.fetch=async(path,options)=>{
    if(path==='/api/filter') { submitted=JSON.parse(options.body);return {ok:true,json:async()=>({id:'batch-filter'})}; }
    return {ok:true,json:async()=>({id:'batch-filter',status:'completed',results:[],total:submitted.papers.length,model:'M'})};
  };
  node('scope').value='all';node('filter').disabled=false;
  node('effort').value='high';node('concurrency').value='4';
  await node('filter').onclick();
  await evaluate('poll(state.job)');
  assert.equal(submitted.papers.length,5);
  assert.equal(new Set(submitted.papers.map(p=>p.paperId)).size,5);
  assert.equal(submitted.context.browse,'merged');
  assert.equal(submitted.effort,'high');
  assert.equal(submitted.concurrency,4);
  evaluate("state.browse='source';state.sourceId='2';render()");
  await node('filter').onclick();
  await evaluate('poll(state.job)');
  assert.deepEqual(submitted.papers.map(p=>p.paperId),['b','shared','b-only','a-only']);
  assert.equal(submitted.context.sourceId,'2');
  assert.equal(submitted.context.label,'B');

  // A merged filter remains browsable by original paper without leaking unrelated results.
  evaluate(`state.results=['a','b','shared','a-only','b-only'].map(id=>({paper:{paperId:id,title:id},relevant:true}));state.tab='filtered';state.sourceId='1';render()`);
  assert.equal(evaluate('viewResults().length'),3);
  assert.doesNotMatch(node('papers').innerHTML,/>b-only ↗/);

  // Batch polling responses from a previous workspace cannot overwrite a new one.
  let resolveBatch;
  context.fetch=()=>new Promise(resolve=>{resolveBatch=resolve});
  const pending=evaluate('pollBatch(state.batch.id,state.version)');
  evaluate("state.version++;state.batch={id:'new-batch',sources:[]}");
  resolveBatch({ok:true,json:async()=>({id:'old-batch',status:'completed',sources:[]})});
  await pending;
  assert.equal(evaluate('state.batch.id'),'new-batch');

  // Spreadsheet encodings and BOMs are decoded before posting CSV text.
  context.utf8=Buffer.from('\ufeff论文标题\nAlpha','utf8');
  context.utf16=Buffer.from('\ufeff论文标题\nAlpha','utf16le');
  assert.equal(evaluate('decodeCSV(utf8)'),'论文标题\nAlpha');
  assert.equal(evaluate('decodeCSV(utf16)'),'论文标题\nAlpha');

  // Browser rendering is paged locally, while AI always receives the full loaded scope.
  evaluate("state.batch=null;state.seed={paperId:'s',title:'S'};state.references=Array.from({length:250},(_,i)=>({paperId:String(i),title:'Paper '+i}));state.tab='references';state.visible=100;state.next.references=null;render()");
  assert.equal((node('papers').innerHTML.match(/<article/g)||[]).length,100);
  assert.equal(node('show-more').hidden,false);
  node('show-more').onclick();
  assert.equal((node('papers').innerHTML.match(/<article/g)||[]).length,200);
  assert.equal(evaluate("scopePapers('references').length"),250);

  // Restoring a batch filter also restores its source and browsing mode.
  evaluate(`history=[{id:'saved',query:'Q',model:'M',status:'completed',total:1,scope:'references',results:[{paper:{paperId:'shared',title:'Shared'},relevant:true}],context:{batchId:'saved-batch',filename:'saved.csv',browse:'source',sourceId:'2',label:'B'}}]`);
  context.fetch=async()=>({ok:true,json:async()=>({id:'saved-batch',filename:'saved.csv',status:'completed',sources:[
    {id:'1',row:2,title:'Alpha',paper:{paperId:'a',title:'Alpha'},references:[],citations:[],next:{references:null,citations:null},errors:{},candidates:[]},
    {id:'2',row:3,title:'Beta',paper:{paperId:'b',title:'Beta'},references:[{paperId:'shared',title:'Shared'}],citations:[],next:{references:null,citations:null},errors:{},candidates:[]}
  ]})});
  await node('history-list').onclick({target:{closest:()=>({dataset:{run:'0'}})}});
  assert.equal(evaluate('state.batch.id'),'saved-batch');
  assert.equal(evaluate('state.sourceId'),'2');
  assert.equal(evaluate('state.seed.paperId'),'b');
  assert.equal(evaluate('state.results[0].paper.paperId'),'shared');
  assert.equal(node('effort').value,'default','Legacy history should restore model-default effort');
  assert.equal(node('concurrency').value,1);
  evaluate("history[0].effort='low';history[0].concurrency=8");
  await node('history-list').onclick({target:{closest:()=>({dataset:{run:'0'}})}});
  assert.equal(node('effort').value,'low');
  assert.equal(node('concurrency').value,8);
  assert.match(node('progress').textContent,/thinking low · 并行 8/);
  console.log('7 batch frontend regression scenarios passed');

  // Every export scope uses the current source/merged view, independently of display filters.
  evaluate(String.raw`
    const csvRef={paperId:'ref',title:'Paper, "Quoted"\n第二行',url:'https://example.org/ref'};
    const csvCite={paperId:'cite',title:'Citation',externalIds:{ArXiv:'1706.03762'}};
    const csvOther={paperId:'other-ref',title:'Other reference'};
    const csvSeed={paperId:'csv-seed',title:'Seed title',url:'https://www.semanticscholar.org/paper/csv-seed'};
    state.batch={id:'csv',filename:'papers.csv',status:'completed',sources:[
      {id:'1',row:2,label:'Seed alias',title:'Seed title',url:'https://arxiv.org/abs/1234.56789',paper:csvSeed,references:[csvRef,csvSeed],citations:[csvRef,csvCite],next:{references:null,citations:null},errors:{},candidates:[]},
      {id:'2',row:3,label:'Other',title:'Other',paper:{paperId:'other-seed',title:'Other'},references:[csvRef,csvOther],citations:[],next:{references:null,citations:null},errors:{},candidates:[]}
    ]};state.browse='source';state.sourceId='1';state.seed=csvSeed;
    state.results=[{paper:csvRef,relevant:true},{paper:csvCite,relevant:false},{paper:csvSeed,relevant:null,error:true},{paper:csvOther,relevant:true}];
    state.visible=1;state.tab='filtered';
  `);
  node('text-filter').value='does not match';node('only-relevant').checked=false;
  assert.equal(evaluate("exportPapers('related').length"),3);
  assert.equal(evaluate("exportPapers('references').length"),2);
  assert.equal(evaluate("exportPapers('citations').length"),2);
  assert.equal(evaluate("exportPapers('filtered').length"),1,'CSV filter export includes matching papers only');
  evaluate("state.browse='merged'");
  assert.equal(evaluate("exportPapers('related').length"),4);
  assert.equal(evaluate("exportPapers('filtered').length"),2);
  const csv=evaluate("csvText(exportPapers('related'))");
  assert.ok(csv.startsWith('\ufeff"简称","论文标题","论文链接"\r\n'));
  assert.ok(csv.includes('"Paper, ""Quoted""\n第二行","Paper, ""Quoted""\n第二行","https://example.org/ref"'));
  assert.ok(csv.includes('"Seed alias","Seed title","https://arxiv.org/abs/1234.56789"'));
  assert.ok(csv.includes('https://arxiv.org/abs/1706.03762'));
  assert.ok(csv.endsWith('\r\n'));
  if(process.env.PAPER_ATLAS_TEST_CSV) fs.writeFileSync(process.env.PAPER_ATLAS_TEST_CSV,csv);

  // Exercise the ZIP download callback; both CSV payloads retain their format and BOM.
  let downloadedBlob, downloadedName, bundleRequest, downloadCount=0;
  context.URL=class extends URL {
    static createObjectURL(blob){downloadedBlob=blob;return 'blob:test-csv'}
    static revokeObjectURL(){}
  };
  context.document.createElement=()=>({click(){downloadedName=this.download;downloadCount++}});
  context.fetch=async(path,options)=>{
    assert.equal(path,'/api/export');
    bundleRequest=JSON.parse(options.body);
    return {ok:true,blob:async()=>new Blob(['zip test response'],{type:'application/zip'})};
  };
  node('export-scope').value='citations';
  node('complete-graph').checked=false;
  await node('export').onclick();
  assert.equal(downloadedName,'paper-atlas-citations.zip');
  assert.equal(downloadedBlob.type,'application/zip');
  const downloadedBytes=Buffer.from(bundleRequest.papersCsv,'utf8');
  assert.deepEqual([...downloadedBytes.subarray(0,3)],[0xef,0xbb,0xbf]);
  assert.ok(downloadedBytes.toString('utf8').includes('"论文标题"'));
  assert.equal(bundleRequest.citationsCsv,'\ufeff"source","target"\r\n');
  if(process.env.PAPER_ATLAS_TEST_BUNDLE) fs.writeFileSync(process.env.PAPER_ATLAS_TEST_BUNDLE,JSON.stringify(bundleRequest));

  // Invalid parallelism cannot trigger an API call.
  let invalidCalls=0;
  context.fetch=async()=>{invalidCalls++;throw Error('must not call')};
  node('filter').disabled=false;node('concurrency').value='1.5';
  await node('filter').onclick();
  assert.equal(invalidCalls,0);
  assert.equal(node('notice').textContent,'并行数量必须是 1–16 的整数。');
  node('concurrency').value='4';

  // Deleting the selected history detaches polling, clears verdicts and keeps the batch.
  evaluate("history=[{id:'delete-me',query:'Q',results:[]}];state.job='delete-me';state.resultQuery='Q'");
  let resolveOldPoll;
  context.fetch=()=>new Promise(resolve=>{resolveOldPoll=resolve});
  const oldPoll=evaluate("poll('delete-me')");
  const batchId=evaluate('state.batch.id'), batchVersion=evaluate('state.version');
  let deletePath;
  context.fetch=async path=>{deletePath=path;return {ok:true,json:async()=>({ok:true,cancelling:true})}};
  const deleteButton={dataset:{deleteRun:'delete-me'},disabled:false};
  await node('history-list').onclick({target:{closest:selector=>selector==='[data-delete-run]'?deleteButton:null}});
  assert.equal(deletePath,'/api/jobs/delete-me/delete');
  assert.equal(evaluate('history.length'),0);
  assert.equal(evaluate('state.job'),null);
  assert.equal(evaluate('state.results.length'),0);
  assert.equal(evaluate('state.batch.id'),batchId);
  assert.equal(evaluate('state.version'),batchVersion,'Deletion must preserve the batch progress poller');
  resolveOldPoll({ok:true,json:async()=>({results:[{paper:{paperId:'old',title:'Old'}}],status:'completed'})});
  await oldPoll;
  assert.equal(evaluate('state.results.length'),0,'Late polling must not resurrect deleted verdicts');
  assert.match(node('notice').textContent,/已删除历史并请求取消任务/);

  // Failed deletion leaves the row available for retry.
  context.fetch=async()=>({ok:false,json:async()=>({error:'delete failure'})});
  const failedButton={dataset:{deleteRun:'failed-delete'},disabled:false};
  await node('history-list').onclick({target:{closest:selector=>selector==='[data-delete-run]'?failedButton:null}});
  assert.equal(failedButton.disabled,false);
  assert.equal(node('notice').textContent,'delete failure');
  console.log('5 CSV/settings/history regression scenarios passed');

  // Reproduce the actual incident: legacy "completed" runs with only HTTP 429 failures.
  evaluate(`state.batch=null;state.seed={paperId:'seed',title:'Seed'};state.job='quota-failure';state.tab='filtered';state.visible=100`);
  const failedResults=[
    {paper:{paperId:'f1',title:'Human Demonstration'},relevant:null,error:true,reason:'上游 API HTTP 429。OpenAI API 预付额度已耗尽。'},
    {paper:{paperId:'f2',title:'Tutorial Learning'},relevant:null,error:true,reason:'上游 API HTTP 429。OpenAI API 预付额度已耗尽。'}
  ];
  context.fetch=async()=>({ok:true,json:async()=>({id:'quota-failure',status:'completed',total:2,results:failedResults,model:'M'})});
  node('only-relevant').checked=true;node('text-filter').value='';
  await evaluate("poll('quota-failure')");
  assert.equal(evaluate('state.resultStatus'),'failed');
  assert.equal(node('filter-status').hidden,false);
  assert.match(node('filter-status').textContent,/没有获得有效的 AI 判断/);
  assert.match(node('filter-status').textContent,/预付额度已耗尽/);
  assert.match(node('progress').textContent,/有效判断 0\/2/);
  assert.match(node('progress').textContent,/请求失败 2/);
  assert.equal((node('papers').innerHTML.match(/<article/g)||[]).length,2,'All-failed runs must reveal failures even when only-matches is checked');
  assert.match(node('coverage').textContent,/有效判断 0 篇/);
  evaluate("history=[{id:'quota-failure',created:1,status:'completed',total:2,query:'Q',results:state.results}];renderHistory()");
  assert.match(node('history-list').innerHTML,/筛选失败/);
  assert.doesNotMatch(node('history-list').innerHTML,/已完成/);

  // Mixed valid negatives and failures are partial results, with visible warning and counts.
  evaluate("state.results=[{paper:{paperId:'n',title:'Negative'},relevant:false},{paper:{paperId:'e',title:'Failed'},relevant:null,error:true,reason:'temporary error'}];state.resultStatus=filterState({status:'completed',results:state.results});state.resultError='temporary error';render()");
  assert.equal(evaluate('state.resultStatus'),'partial');
  assert.equal(node('filter-status').hidden,false);
  assert.match(node('coverage').textContent,/有效判断 1 篇 · 相关 0 · 不相关 1 · 请求失败 1/);
  assert.match(node('papers').innerHTML,/另有 1 篇请求失败/);

  // A real all-negative result remains distinguishable from a failed request.
  evaluate("state.results=[{paper:{paperId:'n',title:'Negative'},relevant:false,reason:'Does not match'}];state.resultStatus='completed';state.resultError='';render()");
  assert.equal(node('filter-status').hidden,true);
  assert.match(node('coverage').textContent,/有效判断 1 篇 · 相关 0 · 不相关 1 · 请求失败 0/);
  assert.match(node('papers').innerHTML,/暂无匹配项/);
  console.log('3 failed-filter visibility regression scenarios passed');

  // Reconcile both API directions into one induced graph; retain reverse edges, remove duplicates/self/outside edges.
  evaluate(`
    const graphA={paperId:'a',title:'A'},graphB={paperId:'b',title:'B'},graphC={paperId:'c',title:'C'},graphOutside={paperId:'outside',title:'Outside'};
    state.batch={id:'graph',sources:[
      {id:'1',label:'A',paper:graphA,references:[graphB,graphC,graphB,graphA,graphOutside],citations:[],next:{references:null,citations:null}},
      {id:'2',label:'B',paper:graphB,references:[graphC],citations:[graphA,graphC],next:{references:null,citations:null}},
      {id:'3',label:'C',paper:graphC,references:[graphB],citations:[graphA,graphB],next:{references:null,citations:null}}
    ]};state.sourceId='1';state.browse='merged';
    const graphPapers=[graphA,graphB,graphC];
  `);
  context.fetch=async()=>{throw Error('Loaded graph must not call API')};
  const edges=await evaluate('citationEdges(graphPapers,graphSources(),true)');
  assert.deepEqual(JSON.parse(JSON.stringify(edges)),[['a','b'],['a','c'],['b','c'],['c','b']]);
  if(process.env.PAPER_ATLAS_TEST_GRAPH_BUNDLE) {
    context.testGraphEdges=edges;
    fs.writeFileSync(process.env.PAPER_ATLAS_TEST_GRAPH_BUNDLE,JSON.stringify({papersCsv:evaluate('csvText(graphPapers)'),citationsCsv:evaluate('citationsCsv(testGraphEdges,paperRows(graphPapers))')}));
  }
  assert.equal(evaluate("citationsCsv([['a','b']],paperRows(graphPapers))"),'\ufeff"source","target"\r\n"A","B"\r\n');
  assert.throws(()=>evaluate("citationsCsv([['a','outside']],paperRows(graphPapers))"),/清单之外/);
  evaluate("state.results=[{paper:graphA,relevant:true},{paper:graphB,relevant:false},{paper:graphC,relevant:true}]");
  assert.deepEqual(JSON.parse(JSON.stringify(await evaluate("citationEdges(exportPapers('filtered'),graphSources(),false)"))),[['a','c']]);
  evaluate("state.browse='source';state.batch.sources[0].references=[graphB,graphC]");
  // B and C are in A's exported references; their already loaded lists supply edges even outside the current source view.
  assert.deepEqual(JSON.parse(JSON.stringify(await evaluate("citationEdges(exportPapers('references'),graphSources(),false)"))),[['b','c'],['c','b']]);

  // Discover non-seed edges, resume partial reference pages, and skip complete sources.
  let graphRequests=[];
  context.fetch=async path=>{
    const params=new URL('http://localhost'+path).searchParams;
    graphRequests.push([params.get('id'),Number(params.get('offset'))]);
    const data=params.get('id')==='a'?(params.get('offset')==='100'?{data:['c','outside'],next:1100}:{data:['b'],next:null}):{data:['b'],next:null};
    return {ok:true,json:async()=>data};
  };
  const completed=await evaluate("citationEdges(graphPapers,[{id:'a',references:['b'],citations:[],next:100,complete:false},{id:'b',references:[],citations:[],next:null,complete:true}],true)");
  assert.deepEqual(graphRequests,[['a',100],['a',1100],['c',0]]);
  assert.deepEqual(JSON.parse(JSON.stringify(completed)),[['a','b'],['a','c'],['c','b']]);
  context.fetch=async()=>({ok:true,json:async()=>({data:[],next:0})});
  await assert.rejects(()=>evaluate('citationEdges(graphPapers,[],true)'),/分页游标无效/);

  // Same labels/titles must still identify different papers uniquely in both files.
  const labels=evaluate("paperRows([{paperId:'x',title:'Same',label:'Duplicate'},{paperId:'y',title:'Same',label:'Duplicate'},{paperId:'z',title:'Other',label:'Duplicate [x]'}])");
  assert.equal(new Set(labels.map(p=>p.label)).size,3);
  context.graphLabels=labels;
  const labelCsv=evaluate("citationsCsv([['x','y']],graphLabels)");
  assert.ok(labelCsv.includes('"'+labels[0].label+'","'+labels[1].label+'"'));

  // Failures and cancellation never produce a graph that silently omits unfinished lookups.
  evaluate("state.batch=null;state.seed={paperId:'seed',title:'Seed'};state.references=graphPapers;state.citations=[];state.next={references:null,citations:null}");
  node('export-scope').value='references';node('complete-graph').checked=true;
  context.fetch=async()=>({ok:false,json:async()=>({error:'HTTP 429'})});
  const beforeFailure=downloadCount;
  await node('export').onclick();
  assert.equal(downloadCount,beforeFailure);
  assert.match(node('export-progress').textContent,/导出失败，未生成文件/);
  assert.equal(node('export').disabled,false);
  let lookupStarted=false;
  context.fetch=async(path,options)=>new Promise((resolve,reject)=>{
    lookupStarted=true;
    options.signal.addEventListener('abort',()=>reject(Error('aborted')),{once:true});
  });
  const pendingExport=node('export').onclick();
  assert.equal(lookupStarted,true);
  node('cancel-export').onclick();
  await pendingExport;
  assert.equal(downloadCount,beforeFailure);
  assert.equal(evaluate('state.exporting'),false);
  assert.equal(node('cancel-export').hidden,true);
  assert.match(node('export-progress').textContent,/已取消/);
  console.log('4 citation graph export regression scenarios passed');

  // Publisher-withheld reference lists produce a usable export with an explicit missing-data report.
  let restrictedBundle, referenceQueries=[];
  context.fetch=async(path,options)=>{
    if(path==='/api/export') {
      restrictedBundle=JSON.parse(options.body);
      return {ok:true,blob:async()=>new Blob(['ZIP with warnings'],{type:'application/zip'})};
    }
    const id=new URL('http://localhost'+path).searchParams.get('id');
    referenceQueries.push(id);
    return {ok:true,json:async()=>id==='a'?{data:[],next:null,unavailable:true,warning:'因出版方限制，Semantic Scholar 未提供参考文献列表。'}:{data:id==='b'?['a']:[],next:null}};
  };
  const beforeRestricted=downloadCount;
  await node('export').onclick();
  assert.equal(downloadCount,beforeRestricted+1);
  assert.deepEqual(referenceQueries,['a','b','c'],'Unavailable data must not block subsequent papers');
  assert.ok(restrictedBundle.citationsCsv.includes('"B","A"'));
  assert.ok(restrictedBundle.warningsCsv.includes('"paperId","简称","论文标题","原因"'));
  assert.ok(restrictedBundle.warningsCsv.includes('"a","A","A","因出版方限制'));
  assert.match(node('export-progress').textContent,/有 1 篇参考文献不可用，图可能缺边/);
  assert.match(node('notice').textContent,/缺失说明已随 ZIP 导出/);

  // A known unavailable list must not be mistaken for a fully loaded empty list.
  evaluate("state.seed=graphA;state.references=[graphC];state.citations=[];state.next={references:null,citations:null};state.relationWarnings={references:'出版方限制'}");
  assert.equal(evaluate('graphSources()[0].complete'),false);
  let knownWarnings=[];
  context.onKnownUnavailable=warning=>knownWarnings.push(warning);
  context.fetch=async()=>{throw Error('Known unavailable metadata should not need another query')};
  const knownEdges=await evaluate("citationEdges(graphPapers,[...graphSources(),{id:'b',references:[],citations:[],complete:true},{id:'c',references:[],citations:[],complete:true}],true,undefined,undefined,onKnownUnavailable)");
  assert.deepEqual(JSON.parse(JSON.stringify(knownEdges)),[['a','c']]);
  assert.equal(knownWarnings.length,1);
  assert.equal(knownWarnings[0].paperId,'a');
  console.log('1 unavailable citation data regression scenario passed');
})().catch(error=>{console.error(error);process.exitCode=1});

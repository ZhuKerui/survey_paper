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
  URL, URLSearchParams, Blob, Map, setTimeout:()=>{}, console,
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
  console.log('5 frontend state regression checks passed');
})().catch(error=>{console.error(error);process.exitCode=1});

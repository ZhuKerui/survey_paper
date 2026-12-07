const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const context=vm.createContext({window:{},console});
vm.runInContext(fs.readFileSync(__dirname+'/../static_v2/graph.js','utf8'),context);
const Graph=context.window.PaperGraph;
const input={papers:[
  {paperId:'a',title:'Origin',label:'简称 A',date:'2023-01-01',citationCount:0,imported:true},
  {paperId:'b',title:'Neighbor <agent>',date:'2026-06-02',citationCount:100,firstAuthor:{name:'Alice Smith'}},
  {paperId:'c',title:'Isolated',citationCount:null},
  {paperId:'a',title:'Duplicate'}
],edges:[{source:'a',target:'b'},{source:'a',target:'b'},{source:'b',target:'a'},
  {source:'a',target:'a'},{source:'a',target:'missing'}]};
const before=JSON.stringify(input), graph=Graph.model(input);
assert.equal(graph.nodes.length,3);
assert.equal(graph.edges.length,2);
assert.deepEqual([...graph.byId.get('a').outgoing],['b']);
assert.deepEqual([...graph.byId.get('a').incoming],['b']);
assert.equal(graph.byId.get('c').neighbors.size,0,'Isolated selected papers must remain in the graph');
assert.equal(graph.byId.get('b').label,'Smith, 2026');
assert.equal(graph.minYear,2023);assert.equal(graph.maxYear,2026);
assert.ok(graph.byId.get('b').radius>graph.byId.get('a').radius);
assert.notEqual(graph.byId.get('c').color,graph.byId.get('a').color);
for(let i=0;i<180;i++)Graph.layoutStep(graph,1-i/200);
assert.ok(graph.nodes.every(node=>[node.x,node.y,node.vx,node.vy].every(Number.isFinite)));
assert.equal(JSON.stringify(input),before,'Presentation and layout never mutate snapshot paper metadata');
assert.equal(Graph.model({papers:[],edges:[]}).nodes.length,0);
const single=Graph.model({papers:[{paperId:'single'}],edges:[]});
Graph.layoutStep(single,1);assert.ok(Number.isFinite(single.nodes[0].x));
const large=Graph.model({papers:Array.from({length:1000},(_,i)=>({paperId:String(i),citationCount:i,date:'2025-01-01'})),
  edges:Array.from({length:999},(_,i)=>({source:String(i),target:String(i+1)}))});
for(let i=0;i<30;i++)Graph.layoutStep(large,.7);
assert.equal(large.nodes.length,1000);assert.equal(large.edges.length,999);
assert.ok(large.nodes.every(node=>Number.isFinite(node.x)&&Number.isFinite(node.y)));
console.log('Citation graph direction, deduplication, isolation, labels, citation sizes, years, immutable data and 1000-node layout checks passed');

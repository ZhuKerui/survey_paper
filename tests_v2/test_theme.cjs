const fs=require('node:fs');
const vm=require('node:vm');
const assert=require('node:assert/strict');
const source=fs.readFileSync(__dirname+'/../static_v2/theme.js','utf8');
const key='paper-atlas-v2-theme';

function boot({saved=null,dark=false,blocked=false,withMedia=true}={}){
  const values=new Map(saved===null?[]:[[key,saved]]),domEvents={},windowEvents={},mediaEvents={};
  const root={dataset:{}},toggle={checked:false,addEventListener(name,fn){this[name]=fn}};
  let mounted=false,writes=0;
  const media={matches:dark,addEventListener(name,fn){mediaEvents[name]=fn}};
  vm.runInNewContext(source,{
    document:{documentElement:root,getElementById:()=>mounted?toggle:null,addEventListener:(name,fn)=>{domEvents[name]=fn}},
    window:{...(withMedia?{matchMedia:()=>media}:{}),addEventListener:(name,fn)=>{windowEvents[name]=fn}},
    localStorage:{getItem(name){if(blocked)throw Error('Storage unavailable');return values.get(name)??null},
      setItem(name,value){if(blocked)throw Error('Storage unavailable');writes++;values.set(name,value)}},
  });
  return {root,toggle,values,get writes(){return writes},
    mount(){mounted=true;domEvents.DOMContentLoaded()},
    change(checked){toggle.checked=checked;toggle.change({target:toggle})},
    system(dark){media.matches=dark;mediaEvents.change?.()},
    storage(newValue,eventKey=key){windowEvents.storage({key:eventKey,newValue})}};
}

// Saved preferences apply before the DOM or stylesheet is ready, then survive reload.
const saved=boot({saved:'dark'});
assert.equal(saved.root.dataset.theme,'dark');assert.equal(saved.writes,0);
saved.mount();assert.equal(saved.toggle.checked,true);
saved.change(false);assert.equal(saved.root.dataset.theme,'light');assert.equal(saved.values.get(key),'light');
saved.system(true);assert.equal(saved.root.dataset.theme,'light','Explicit choices override later OS changes');
assert.equal(boot({saved:saved.values.get(key),dark:true}).root.dataset.theme,'light');

// Without a valid preference the OS controls appearance, including live changes.
const automatic=boot({saved:'invalid',dark:true});
assert.equal(automatic.root.dataset.theme,'dark');automatic.mount();
automatic.system(false);assert.equal(automatic.root.dataset.theme,'light');assert.equal(automatic.toggle.checked,false);
assert.equal(automatic.writes,0,'Following the OS does not create a manual preference');
automatic.change(true);automatic.system(false);assert.equal(automatic.root.dataset.theme,'dark');

// Changing another tab's theme syncs the switch without a storage-write loop.
const synced=boot();synced.mount();
synced.storage('dark');assert.equal(synced.root.dataset.theme,'dark');assert.equal(synced.toggle.checked,true);
synced.storage('light','paper-atlas-v2-workspace');assert.equal(synced.root.dataset.theme,'dark');
synced.storage(null,null);assert.equal(synced.root.dataset.theme,'light');assert.equal(synced.toggle.checked,false);
assert.equal(synced.writes,0);

// Privacy settings or unavailable storage never prevent switching in this session.
const unavailable=boot({dark:true,blocked:true});unavailable.mount();unavailable.change(false);
assert.equal(unavailable.root.dataset.theme,'light');assert.equal(unavailable.toggle.checked,false);
unavailable.system(true);assert.equal(unavailable.root.dataset.theme,'light');
assert.equal(boot({withMedia:false}).root.dataset.theme,'light');
console.log('Theme early restore, persistence, OS preference, tab synchronization and unavailable-storage checks passed');

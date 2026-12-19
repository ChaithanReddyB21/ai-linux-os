'use strict';
// Offline, deliberately minimal DOM contract over the production render function.
// Native browser layout, navigation, and accessibility API are outside this check.
const assert = require('node:assert/strict');
const fs = require('node:fs');
const vm = require('node:vm');
const path = require('node:path');
class Element {
  constructor(name) { this.name=name; this.children=[]; }
  append(...children) { this.children.push(...children); }
  querySelector() { return this; }
  setAttribute() {}
  addEventListener() {}
  get content() { return this; }
  get elements() { return {namedItem:() => this}; }
  get text() {return this.children.map(x=>x instanceof Element?x.text:x).join('');}
  all(name) {return this.children.filter(x=>x instanceof Element).flatMap(e=>(e.name===name?[e]:[]).concat(e.all(name)));}
}
const document = {getElementById: ()=>new Element('div'), querySelectorAll:()=>[],querySelector:()=>new Element('a'),
  importNode:x=>x,createElement:name=>new Element(name),createElementNS:(_ns,name)=>new Element(name)};
const js=fs.readFileSync(path.join(__dirname,'../ui/app.js'),'utf8');
const ctx=vm.createContext({document,window:{addEventListener(){}},Intl});
assert.ok(/\brender\(\);\s*refresh\(\);\s*$/.test(js));
vm.runInContext(js.replace(/\brender\(\);\s*refresh\(\);\s*$/,''),ctx);
const {now,status,after}=JSON.parse(fs.readFileSync(0,'utf8'));
function render(s) {ctx.input=s;ctx.now=now;return vm.runInContext('snapshot=input;brief(records("today"),records("routines"),Date.parse(now));',ctx);}
const full=render(status);
assert.match(full.text,/2 open tasks · 1 carried over · 1 completed\./);
assert.match(full.text,/Times in Asia\/Kolkata/);
assert.deepEqual(full.all('time').map(e=>e.text),['08:00','08:30','19:00']);
assert.deepEqual(full.all('li').map(e=>e.all('span')[0].text),['Due now','Soon <not markup>','At dinner']);
assert.match(full.text,/Due at last refresh; not yet posted/);
assert.match(full.text,/Next after today: Next morning/);
assert.match(full.text,/1 earlier reminder is still due at last refresh\./);
assert.doesNotMatch(full.text,/Paused should stay hidden/);
assert.equal(full.all('a')[0].href,'#routines');
assert.match(render(after).text,/1 open task · 2 completed\./);
assert.doesNotMatch(render(after).text,/carried over/);
const offline=render({...status,routines_available:false});
assert.match(offline.text,/Task totals unavailable/);
assert.match(offline.text,/Reminder schedule unavailable/);
assert.doesNotMatch(offline.text,/No open tasks/);
const missing=render({...status,routines:[{title:'Unknown',paused:false,next_at:'no timestamp'}]});
assert.match(missing.text,/Some reminder times are unavailable/);
assert.doesNotMatch(missing.text,/No next reminders scheduled for today/);
const empty=render({...status,routines:[],today:[]});
assert.match(empty.text,/No open tasks/);
assert.match(empty.text,/No next reminders scheduled for today/);
console.log('PASS TODAY_BRIEF_LOCAL_DATA_RENDER');

'use strict';
const fs=require('node:fs'), vm=require('node:vm'), path=require('node:path'), assert=require('node:assert/strict');
class Element {
  constructor(name){this.name=name;this.children=[];this.attrs={};}
  append(...xs){this.children.push(...xs);}
  querySelector(){return this;}
  setAttribute(k,v){this.attrs[k]=v;}
  get content(){return this;}
  get elements(){return {namedItem:()=>this};}
  addEventListener(){}
  all(name){return this.children.filter(c=>c instanceof Element).flatMap(c=>(c.name===name?[c]:[]).concat(c.all(name)));}
  get text(){return this.children.map(x=>x instanceof Element?x.text:x).join('');}
}
const create=n=>new Element(n), document={getElementById:create,querySelectorAll:()=>[],querySelector:create,
  createElement:create,createElementNS:(_,n)=>create(n),importNode:x=>x};
const ctx=vm.createContext({document,window:{addEventListener(){}},TextEncoder, Intl});
const js=fs.readFileSync(path.join(__dirname,'../ui/app.js'),'utf8');
vm.runInContext(js.replace(/\brender\(\);\s*refresh\(\);\s*$/,''),ctx);
ctx.w=JSON.parse(fs.readFileSync(0,'utf8'));
const render=()=>vm.runInContext('weekState={value:w};renderWeek();',ctx);
const view=render();
assert.equal(view.all('section').length,7);
assert.equal(view.all('time').length,7);
assert.equal(view.all('button')[0].text,'Export week…');
assert.equal(view.all('strong')[0].text,ctx.w.events[0].title);
const file=vm.runInContext('weekFile(w)',ctx);
const lines=file.split('\r\n');
assert.ok(lines.every(line=>Buffer.byteLength(line)<=75));
assert.equal(lines.filter(l=>l==='BEGIN:VEVENT').length,7);
assert.equal(lines.filter(l=>l.startsWith('UID:')).length,new Set(lines.filter(l=>l.startsWith('UID:'))).size);
assert.ok(!file.includes('RRULE')&&!file.includes('VALARM'));
const unfolded=file.replaceAll('\r\n ','');
const expected=ctx.w.events[0].title.replaceAll('\\','\\\\').replaceAll(',','\\,').replaceAll(';','\\;');
assert.ok(unfolded.includes('SUMMARY:'+expected+'\r\n'));
ctx.w.unknown=1;
assert.match(render().text,/Partial schedule/); assert.equal(render().all('button').length,0);
ctx.w.events=[];assert.match(render().text,/No reminders shown/);
ctx.w.unknown=0;
assert.match(render().text,/No upcoming reminders/);

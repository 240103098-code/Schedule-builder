// Run with: node tests/waitlist-calendar.cjs
const assert = require('node:assert/strict');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');
const root = path.resolve(__dirname, '..');
class Element {
  constructor(tag){ this.tag = tag; this.children = []; this.style = {}; this.className = ''; }
  appendChild(child){ this.children.push(child); return child; }
  get classList(){ return {add: name => { this.className += ' ' + name; }}; }
}
const context = {document:{createElement:tag => new Element(tag)}};
vm.createContext(context);
['waitlist-calendar.js','timetable.js'].forEach(file =>
  vm.runInContext(fs.readFileSync(path.join(root, 'public', file), 'utf8'), context));
const build = context.WaitlistCalendar.buildEvents;
const meeting = {day_of_week:1, start_time:'09:00', end_time:'09:50', week_pattern:'odd_weeks'};
const sections = ['A.L','A.P','B.L','B.P','C.L','C.P'].map(id => ({
  section:id, course:id[0], name:'Course ' + id[0], parent:id.endsWith('.P') ? id[0]+'.L' : null,
  meetings:[{...meeting}], quota:20, available:0
}));
const enrolled = {id:1, course:'A', lecture:'A.L', practice:'A.P'};
const queued = {id:2, course:'B', lecture:'B.L', practice:'B.P', status:'waiting', position:3};
const data = {sections, enrollments:[enrolled], waitlists:[
  {...enrolled, status:'enrolled'}, queued,
  {course:'C', lecture:'C.L', practice:'C.P', status:'cancelled'}
]};
let events = build(data, 'C.L', 'C.P');
assert.equal(events.length, 6, 'Enrolled, queued and selected pairs must all be present');
for (const [prefix,state] of [['A','enrolled'],['B','waitlisted'],['C','selected']]){
  assert(events.filter(e=>e.section.startsWith(prefix)).every(e=>e.registration_status===state));
}
assert(events.filter(e=>e.section.startsWith('B')).every(e=>e.registration_label.includes('#3')));
assert(events.every(e=>e.week_pattern==='odd_weeks'));
assert.equal(events.find(e=>e.section==='A.P').type, 'practice');
events = build(data, 'A.L', 'A.P');
assert.equal(events.length, 4, 'Selecting an enrolled pair must not duplicate its cards');
assert.equal(events.find(e=>e.section==='A.L').registration_label, 'Enrolled · Selected');
assert.equal(build({...data, waitlists:[]}, '', '').length, 2, 'Enrolled courses remain without any selection');
assert.equal(build({...data, enrollments:[], waitlists:[]}, '', '').length, 0);
events = build({...data, enrollments:[], waitlists:[{...queued,status:'blocked',reason:'Account hold'}]}, '', '');
assert(events.every(e=>e.registration_label.includes('Blocked') && e.registration_label.includes('Account hold')));
assert.equal(events.length, 2);
events = build({...data, enrollments:[enrolled, {...queued,id:2}],waitlists:[]}, '', '');
assert(events.filter(e=>e.section.startsWith('B')).every(e=>e.registration_status==='enrolled'),
  'A promoted waitlist pair must change to the enrolled style');
assert.equal(build({...data,enrollments:[],waitlists:[]},'C.L','C.P').length,2,
  'Dropped and cancelled courses must disappear when not selected');
assert.equal(build({...data,sections:sections.filter(s=>s.section!=='B.P')},'','').length,3,
  'An unpublished section must not crash rendering');
function descendants(node){ return [node, ...node.children.flatMap(descendants)]; }
events = build(data, 'C.L', 'C.P');
const board = context.ScheduleTimetable.render(events, 'Registration calendar');
const nodes = descendants(board);
const cards = nodes.filter(n=>n.className.split(' ').includes('lesson-card'));
assert.equal(cards.length,6, 'Overlapping statuses must remain visible as separate cards');
['enrolled','waitlisted','selected'].forEach(state =>
  assert.equal(cards.filter(c=>c.className.includes('is-registration-'+state)).length,2));
assert.equal(nodes.filter(n=>n.className==='lesson-registration').length,6);
const generic = descendants(context.ScheduleTimetable.render([{day:'Mon',start:'09:00',end:'09:50',name:'Other view'}], 'Other'));
assert.equal(generic.filter(n=>n.className==='lesson-registration').length,0,
  'Other timetable views must not gain registration badges');
console.log('PASS: enrolled/queued/selected merge, deduplication, status transitions, blocked/cancelled/dropped records, overlapping cards and shared renderer compatibility.');

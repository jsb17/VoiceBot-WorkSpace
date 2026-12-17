import assert from 'node:assert/strict';
import {buildAgentTabs,calendarCells} from '../frontend/reportModel.js';
import {unreadReport,shouldShowReportToast} from '../../../frontend/src/reportNotifications.js';

const report={agent_catalog:[
 {name:'피클',aliases:['Pickle'],status:'국내 이용 가능',call_confirmed:true},
 {name:'에이닷올',aliases:['에이닷 올','A. all'],status:'국내 출시 예정',call_confirmed:true},
 {name:'소식 없는 Agent',aliases:[],status:'국내 이용 가능',call_confirmed:true}
],updates:[{company:'Pickle',title:'새 소식'},{company:'에이닷 올',title:'출시 예정 소식'},{company:'ClawCall',title:'추적 소식'}]};
const tabs=buildAgentTabs(report);
assert.deepEqual(new Set(tabs.map(t=>t.name)),new Set(['전체','피클','에이닷올','ClawCall','소식 없는 Agent']));
assert.equal(tabs.find(t=>t.name==='에이닷올').facts.length,1);
assert.equal(tabs.find(t=>t.name==='소식 없는 Agent').facts.length,0);
assert.ok(!tabs.some(t=>t.name==='출시 예정·확인 중'));
const cells=calendarCells('2024-02');
assert.ok(cells.includes('2024-02-29'));
assert.ok(!cells.includes('2024-02-30'));
assert.equal(cells.length%7,0);
assert.equal(cells.filter(Boolean).length,29);
const notice={date:'2026-12-16',revision:'one',ready:true};
assert.equal(unreadReport(notice,{}),notice);
assert.equal(unreadReport(notice,{'2026-12-16':'one'}),null);
assert.equal(unreadReport({...notice,ready:false},{}),null);
assert.ok(unreadReport({...notice,revision:'two'},{'2026-12-16':'one'}));
console.log('PASS: named Agent tabs, leap-month calendar and exact-version unread state.');

assert.equal(shouldShowReportToast(notice,{},{}),true);
assert.equal(shouldShowReportToast(notice,{'2026-12-16':'one'},{}),false);
assert.equal(shouldShowReportToast(notice,{}, {'2026-12-16':'one'}),false);
assert.equal(shouldShowReportToast({...notice,ready:false},{},{},true),false);
assert.equal(shouldShowReportToast({...notice,revision:'two'},{'2026-12-16':'two'},{'2026-12-16':'one'},true),true);
console.log('PASS: toast deduplication, notification time, and live regeneration while viewing.');

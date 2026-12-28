import assert from 'node:assert/strict';
import {desktopStatus,enableDesktopNotifications,showDesktopReport} from '../frontend/src/desktopNotifications.js';
assert.equal(desktopStatus({isSecureContext:false}).available,false);
await assert.rejects(()=>enableDesktopNotifications({isSecureContext:false}),/HTTPS/);
let requested=0,notices=[];
class Notice{static permission='default';static async requestPermission(){requested++;return Notice.permission='granted'}constructor(title,options){notices.push({title,options})}close(){}}
const env={isSecureContext:true,Notification:Notice,focus(){},location:{assign(){}}};
assert.equal(showDesktopReport({date:'2026-12-23',revision:'1'},env),false);
await enableDesktopNotifications(env);assert.equal(requested,1);
assert.equal(showDesktopReport({date:'2026-12-23',revision:'1'},env),true);
assert.equal(notices[0].options.icon,'/assets/report-notification.svg');
Notice.permission='denied';assert.equal(showDesktopReport({date:'2026-12-23',revision:'2'},env),false);
console.log('PASS: HTTP gate, user permission, OS notification and icon');

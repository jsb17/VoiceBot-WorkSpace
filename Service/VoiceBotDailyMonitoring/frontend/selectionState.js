// Navigation memory belongs to this page lifetime. A new page starts at today.
export const selections=new Map();
export function runSelection(run){return {day:run.day,version:run.version,id:run.id,pickedDay:run.day,pickedVersion:run.version,analysisTab:'result'}}
export function initialSelection(today,runs,saved){
 if(saved)return {...saved};
 const run=runs.find(r=>r.day===today&&r.stats&&['complete','partial'].includes(r.status)&&!r.review_limit);
 return run?runSelection(run):{day:today,version:'',id:'',pickedDay:today,pickedVersion:'',analysisTab:'result'};
}
export function finishedSelection(runs,watching){const run=runs.find(r=>r.id===watching&&r.stats&&['complete','partial','cancelled','test_complete'].includes(r.status));return run?runSelection(run):null}

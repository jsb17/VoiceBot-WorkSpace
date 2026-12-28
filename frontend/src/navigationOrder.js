export const NAVIGATION_KEY='voicebot.workspace.navigation.v1';
export function normalizeOrder(saved,available){
 const allowed=new Set(available),seen=new Set(),result=[];
 for(const id of [...(Array.isArray(saved)?saved:[]),...available])if(typeof id==='string'&&allowed.has(id)&&!seen.has(id)){seen.add(id);result.push(id)}
 return result;
}
export function moveOrder(ids,source,target){
 const from=ids.indexOf(source),to=ids.indexOf(target);
 if(from<0||to<0||from===to)return ids;
 const result=[...ids];result.splice(from,1);result.splice(to,0,source);return result;
}
export function readNavigationOrder(storage){
 try{const value=JSON.parse(storage.getItem(NAVIGATION_KEY)||'null');return value?.version===1&&value.menus&&typeof value.menus==='object'?value:{version:1,services:[],menus:{}}}catch{return {version:1,services:[],menus:{}}}
}
export function saveNavigationOrder(storage,value){
 try{storage.setItem(NAVIGATION_KEY,JSON.stringify(value));return true}catch{return false}
}

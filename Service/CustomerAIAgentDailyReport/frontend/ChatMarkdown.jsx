import React from 'react';
export function safeLink(value){try{const u=new URL(value);return ['http:','https:'].includes(u.protocol)&&!u.username&&!u.password?u.href:null}catch{return null}}
function Inline({text,sources}){
 const parts=String(text).split(/(\*\*[^*\n]+\*\*|\[L[0-9a-f]{10}\])/g);
 return parts.map((part,i)=>part.startsWith('**')&&part.endsWith('**')?<strong key={i}>{part.slice(2,-2)}</strong>:/^\[L[0-9a-f]{10}\]$/.test(part)?sources[part.slice(1,-1)]&&safeLink(sources[part.slice(1,-1)].url)?<a className="rc-inline-source" key={i} href={safeLink(sources[part.slice(1,-1)].url)} target="_blank" rel="noopener noreferrer" title={sources[part.slice(1,-1)].title}>근거↗</a>:null:part);
}
export default function ChatMarkdown({text,sources=[]}){
 const refs=Object.fromEntries(sources.map(s=>[s.id,s])),blocks=[];let bullets=[];
 const flush=()=>{if(bullets.length){blocks.push(<ul key={'u'+blocks.length}>{bullets.map((t,i)=><li key={i}><Inline text={t} sources={refs}/></li>)}</ul>);bullets=[]}};
 for(const line of String(text||'').split('\n')){const match=line.match(/^\s*(?:[-*•]|\d+[.)])\s+(.+)/);if(match){bullets.push(match[1]);continue}flush();if(line.trim())blocks.push(<p key={'p'+blocks.length}><Inline text={line.replace(/^#{1,4}\s+/,'')} sources={refs}/></p>)}flush();
 return <div className="rc-markdown">{blocks}</div>;
}

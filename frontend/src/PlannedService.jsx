import React from 'react';

export default function PlannedService({service}){
 return <main className="planned-service-main"><div className="page-head"><div><span className="eyebrow">GSCS TIMEOUT MONITORING</span><h1>{service.name}</h1><p className="intro">{service.description}</p></div></div><section className="planned-service-placeholder" aria-labelledby="planned-service-heading"><span className="planned-service-illustration" aria-hidden="true"><svg viewBox="0 0 64 64"><rect x="8" y="10" width="42" height="34" rx="8"/><path d="M18 52h22M29 44v8"/><circle cx="45" cy="40" r="13"/><path d="M45 33v8l5 3"/></svg></span><span className="planned-service-status">개발 예정</span><h2 id="planned-service-heading">서비스를 준비하고 있습니다</h2></section></main>;
}

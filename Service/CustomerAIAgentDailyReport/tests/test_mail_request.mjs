import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import {createMailRequestId} from '../frontend/mailRequest.js';

// Reproduce HTTP: randomUUID is absent; getRandomValues remains available.
const httpProvider={getRandomValues:array=>webcrypto.getRandomValues(array)};
const first=createMailRequestId(httpProvider),second=createMailRequestId(httpProvider);
assert.match(first,/^[a-f0-9]{32}$/);assert.notEqual(first,second);
assert.equal(createMailRequestId({...httpProvider,randomUUID(){throw Error('Must not call secure-context-only method')}}).length,32);
for(const provider of [null,{}, {getRandomValues(){throw Error('synthetic provider failure')}}]){
 assert.throws(()=>createMailRequestId(provider),/테스트 요청을 준비하지 못했습니다/);
}
console.log('PASS: HTTP-compatible request IDs, backend-compatible format and preparation error handling');

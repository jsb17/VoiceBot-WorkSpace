// An idempotency key, generated with an API available on the shared HTTP URL.
export function createMailRequestId(provider=globalThis.crypto){
 const message='테스트 요청을 준비하지 못했습니다. 페이지를 새로고침한 뒤 다시 시도해 주세요.';
 try{
  if(typeof provider?.getRandomValues!=='function')throw Error(message);
  const bytes=new Uint8Array(16);provider.getRandomValues(bytes);
  return Array.from(bytes,value=>value.toString(16).padStart(2,'0')).join('');
 }catch{throw Error(message)}
}

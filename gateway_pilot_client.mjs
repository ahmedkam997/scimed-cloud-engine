// One manually authorized synthetic pilot; no research inputs, artifacts or secrets in logs.
import {createHash} from 'node:crypto';
import {pathToFileURL} from 'node:url';
const AUD='scimed-original-gateway-pilot-v1';
export function validateEndpoint(value){
 const u=new URL(value||'');
 if(u.protocol!=='https:'||! /^[a-z0-9]{20}\.supabase\.co$/.test(u.hostname)||u.port||u.username||u.password||u.search||u.hash||u.pathname!=='/functions/v1/scimed-original-gateway-pilot')throw Error('INVALID_ENDPOINT');
 return u;
}
export function digest(lease){if(!/^[a-f0-9]{8}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{4}-[a-f0-9]{12}$/.test(lease||''))throw Error('INVALID_LEASE');return createHash('sha256').update('scimed-synthetic-pilot-v1:'+lease,'utf8').digest('hex');}
export async function pilot(call){
 if((await call({action:'claim'},null)).status!==401)throw Error('UNAUTHENTICATED_NOT_REJECTED');
 if((await call({action:'claim'},'invalid')).status!==401)throw Error('INVALID_TOKEN_NOT_REJECTED');
 const claim=await call({action:'claim'});
 if(claim.status!==200)throw Error('CLAIM_FAILED');
 if(claim.body?.state==='DONE')return 'ALREADY_DONE';
 if(claim.body?.state!=='RUNNING')throw Error('NOT_RUNNING');
 const lease=claim.body.lease;const hash=digest(lease);
 const dup=await call({action:'claim'});if(dup.status!==200||dup.body?.lease!==lease||dup.body?.state!=='RUNNING')throw Error('CLAIM_REPLAY_FAILED');
 const bad=await call({action:'finish',lease,digest:'0'.repeat(64)});if(bad.status!==200||bad.body?.state!=='REJECTED')throw Error('BAD_RESULT_NOT_REJECTED');
 const payload={action:'finish',lease,digest:hash};
 const result=await call(payload);if(result.status!==200||result.body?.state!=='DONE'||result.body?.replay!==false)throw Error('FINISH_FAILED');
 const replay=await call(payload);if(replay.status!==200||replay.body?.state!=='DONE'||replay.body?.replay!==true)throw Error('FINISH_REPLAY_FAILED');
 return 'FRESH_COMPLETION';
}
async function main(){
 const endpoint=validateEndpoint(process.env.SCIMED_GATEWAY_URL);
 const u=new URL(process.env.ACTIONS_ID_TOKEN_REQUEST_URL||'');
 if(u.protocol!=='https:'||u.port||u.username||u.password||!u.hostname.endsWith('.actions.githubusercontent.com')||!process.env.ACTIONS_ID_TOKEN_REQUEST_TOKEN)throw Error('INVALID_RUNNER_CONTEXT');
 u.searchParams.set('audience',AUD);
 const r=await fetch(u,{headers:{Authorization:'Bearer '+process.env.ACTIONS_ID_TOKEN_REQUEST_TOKEN},redirect:'error',signal:AbortSignal.timeout(15000)});
 if(!r.ok)throw Error('IDENTITY_REQUEST_FAILED');const token=(await r.json()).value;
 if(typeof token!=='string'||token.length>24000||token.split('.').length!==3)throw Error('INVALID_IDENTITY');
 const call=async(body,auth=token)=>{const response=await fetch(endpoint,{method:'POST',headers:{'Content-Type':'application/json',...(auth?{Authorization:'Bearer '+auth}:{})},body:JSON.stringify(body),redirect:'error',signal:AbortSignal.timeout(12000)});if(response.status===401)return {status:401};if(!response.ok)return {status:response.status};const text=await response.text();if(text.length>2048)throw Error('OVERSIZED_RESPONSE');return {status:response.status,body:JSON.parse(text)};};
 const state=await pilot(call);console.log('GATEWAY_SYNTHETIC_'+state);if(state!=='FRESH_COMPLETION')process.exitCode=2;
}
if(process.argv[1]&&import.meta.url===pathToFileURL(process.argv[1]).href)main().catch(()=>{console.error('GATEWAY_SYNTHETIC_FAILED');process.exitCode=1;});

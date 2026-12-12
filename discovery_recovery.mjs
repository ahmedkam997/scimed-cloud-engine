// Single approved release probe. No research identifiers or data in public logs.
async function main(){
 const u=new URL(process.env.SCIMED_GATEWAY_URL||'');
 if(u.protocol!=='https:'||! /^[a-z0-9]{20}\.supabase\.co$/.test(u.hostname)||u.port||u.username||u.password||u.search||u.hash||u.pathname!=='/functions/v1/scimed-original-gateway-pilot')throw Error('CONFIG');
 u.pathname='/functions/v1/scimed-discovery-recovery';
 const oidc=new URL(process.env.ACTIONS_ID_TOKEN_REQUEST_URL||'');
 if(oidc.protocol!=='https:'||oidc.username||oidc.password||oidc.port||!oidc.hostname.endsWith('.actions.githubusercontent.com')||!process.env.ACTIONS_ID_TOKEN_REQUEST_TOKEN)throw Error('IDENTITY');
 oidc.searchParams.set('audience','scimed-discovery-recovery-v1');
 const r=await fetch(oidc,{headers:{Authorization:'Bearer '+process.env.ACTIONS_ID_TOKEN_REQUEST_TOKEN},redirect:'error',signal:AbortSignal.timeout(15000)});
 if(!r.ok)throw Error('IDENTITY');
 const token=(await r.json()).value;
 if(typeof token!=='string'||token.length>24000||token.split('.').length!==3)throw Error('IDENTITY');
 const call=async(auth)=>fetch(u,{method:'POST',headers:{'Content-Type':'application/json',...(auth?{Authorization:'Bearer '+auth}:{})},body:'{}',redirect:'error',signal:AbortSignal.timeout(60000)});
 if((await call(null)).status!==401)throw Error('UNAUTHENTICATED');
 const first=await call(token);if(!first.ok)throw Error('PROBE_HTTP_'+first.status);
 const result=await first.json();if(result.state!=='RECORDED')throw Error('NOT_RECORDED');
 const second=await call(token);if(!second.ok||(await second.json()).state!=='RECORDED')throw Error('REPLAY');
 console.log('PRIVATE_DISCOVERY_RECOVERY_EVIDENCE_RECORDED_AND_REPLAY_VERIFIED');
}
main().catch(e=>{const s=String(e?.message||'');console.error(/^PROBE_HTTP_\d{3}$/.test(s)?s:'PRIVATE_DISCOVERY_RECOVERY_PROBE_FAILED');process.exitCode=1;});

// Proof of GitHub-issued identity only; not a production authorization gateway.
// No cloud data, persistent credentials, token logging, or external write.
import { webcrypto } from 'node:crypto';
import { pathToFileURL } from 'node:url';
const { subtle } = webcrypto;
export const ISS = 'https://token.actions.githubusercontent.com';
export const AUD = 'scimed-public-identity-probe-v1';
const decode = s => {
  if (!/^[A-Za-z0-9_-]+$/.test(s)) throw Error('BAD_ENCODING');
  const b = Buffer.from(s, 'base64url');
  if (b.toString('base64url') !== s) throw Error('BAD_ENCODING');
  return b;
};
const object = b => {
  const x = JSON.parse(b.toString('utf8'));
  if (!x || typeof x !== 'object' || Array.isArray(x)) throw Error('BAD_JSON');
  return x;
};
export async function verify(token, jwks, expected, now = Math.floor(Date.now()/1000)) {
  if (typeof token !== 'string' || token.length > 24000) throw Error('BAD_TOKEN');
  const parts = token.split('.');
  if (parts.length !== 3) throw Error('BAD_TOKEN');
  const [h,p,s] = parts;
  const header = object(decode(h));
  if (header.alg !== 'RS256' || typeof header.kid !== 'string' || !header.kid || header.crit || header.jku || header.jwk || header.x5u) throw Error('BAD_HEADER');
  const keys = (jwks?.keys || []).filter(k => k.kid === header.kid && k.kty === 'RSA' && (!k.alg || k.alg === 'RS256') && (!k.use || k.use === 'sig'));
  if (keys.length !== 1) throw Error('KEY_NOT_UNIQUE');
  const key = await subtle.importKey('jwk',keys[0],{name:'RSASSA-PKCS1-v1_5',hash:'SHA-256'},false,['verify']);
  if (key.algorithm.modulusLength < 2048) throw Error('WEAK_KEY');
  if (!await subtle.verify('RSASSA-PKCS1-v1_5',key,decode(s),Buffer.from(h+'.'+p))) throw Error('BAD_SIGNATURE');
  const c=object(decode(p));
  if (c.iss!==ISS || c.aud!==AUD || typeof c.sub!=='string' || !c.sub) throw Error('BAD_ISSUER_AUDIENCE');
  if (!Number.isSafeInteger(c.iat)||!Number.isSafeInteger(c.exp)||c.exp<=now||c.iat>now+30||c.iat<now-900||c.exp<=c.iat||c.exp-c.iat>900 || (c.nbf!==undefined&&(!Number.isSafeInteger(c.nbf)||c.nbf>now+30||c.nbf>=c.exp))) throw Error('BAD_LIFETIME');
  if (c.repository!==expected.repository || c.repository_id!==expected.repository_id || c.ref!=='refs/heads/main' || c.workflow_ref!==expected.workflow_ref || c.sha!==expected.sha || c.workflow_sha!==expected.sha || !['push','workflow_dispatch'].includes(c.event_name) || c.event_name!==expected.event_name) throw Error('BAD_SCOPE');
  return true;
}
async function json(url, options={}) {
  const r=await fetch(url,{...options,redirect:'error',signal:AbortSignal.timeout(15000)});
  if (!r.ok) throw Error('HTTP_'+r.status);
  const b=await r.arrayBuffer();
  if(b.byteLength>1024*1024) throw Error('RESPONSE_TOO_LARGE');
  return object(Buffer.from(b));
}
async function main(){
  const env=process.env;
  const u=new URL(env.ACTIONS_ID_TOKEN_REQUEST_URL || '');
  if(u.protocol!=='https:' || u.username || u.password || u.port || !u.hostname.endsWith('.actions.githubusercontent.com') || !env.ACTIONS_ID_TOKEN_REQUEST_TOKEN) throw Error('INVALID_RUNNER_CONTEXT');
  u.searchParams.set('audience',AUD);
  const {value}=await json(u,{headers:{Authorization:'Bearer '+env.ACTIONS_ID_TOKEN_REQUEST_TOKEN}});
  const jwks=await json(ISS+'/.well-known/jwks');
  await verify(value,jwks,{repository:'ahmedkam997/scimed-cloud-engine',repository_id:'1493506959',workflow_ref:'ahmedkam997/scimed-cloud-engine/.github/workflows/oidc-public-probe.yml@refs/heads/main',sha:env.GITHUB_SHA,event_name:env.GITHUB_EVENT_NAME});
  console.log('OIDC_PUBLIC_IDENTITY_PASS: signature, issuer, audience, lifetime, repository ID, workflow, ref, commit, event verified; no database access');
}
if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href){main().catch(()=>{console.error('OIDC_PUBLIC_IDENTITY_FAILED');process.exitCode=1;});}

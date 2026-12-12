import {test} from 'node:test';
import assert from 'node:assert/strict';
import {webcrypto} from 'node:crypto';
import {verify, ISS, AUD} from './oidc_public_probe.mjs';
const {subtle}=webcrypto;
const keys=await subtle.generateKey({name:'RSASSA-PKCS1-v1_5',modulusLength:2048,publicExponent:new Uint8Array([1,0,1]),hash:'SHA-256'},true,['sign','verify']);
const jwk=await subtle.exportKey('jwk',keys.publicKey);jwk.kid='fixture';jwk.alg='RS256';jwk.use='sig';
const jwks={keys:[jwk]};const now=1700000000;
const expected={repository:'example/fixture',repository_id:'123',workflow_ref:'example/fixture/.github/workflows/test.yml@refs/heads/main',sha:'a'.repeat(40),event_name:'push'};
const claims={iss:ISS,aud:AUD,sub:'repo:example/fixture:ref:refs/heads/main',iat:now-5,exp:now+300,nbf:now-5,ref:'refs/heads/main',workflow_sha:expected.sha,...expected};
const enc=x=>Buffer.from(JSON.stringify(x)).toString('base64url');
async function token(p={},h={}){const hp=enc({alg:'RS256',kid:'fixture',...h})+'.'+enc({...claims,...p});return hp+'.'+Buffer.from(await subtle.sign('RSASSA-PKCS1-v1_5',keys.privateKey,Buffer.from(hp))).toString('base64url');}
test('signed scoped fixture',async()=>assert.equal(await verify(await token(),jwks,expected,now),true));
for(const [name,patch] of Object.entries({audience:{aud:'wrong'},issuer:{iss:'https://example.invalid'},expiry:{exp:now},future:{iat:now+60},long:{exp:now+1800},fork:{repository_id:'456'},ref:{ref:'refs/pull/1/merge'},event:{event_name:'pull_request'},workflow:{workflow_ref:'other'},commit:{sha:'b'.repeat(40)},workflow_commit:{workflow_sha:'b'.repeat(40)},not_before:{nbf:now+60}}))test('reject '+name,async()=>assert.rejects(verify(await token(patch),jwks,expected,now)));
test('reject algorithm substitution',async()=>assert.rejects(verify(await token({},{alg:'none'}),jwks,expected,now)));
test('reject embedded key',async()=>assert.rejects(verify(await token({},{jwk}),jwks,expected,now)));
test('reject changed signature',async()=>{const t=await token();const [h,p,s]=t.split('.');const b=Buffer.from(s,'base64url');b[0]^=1;await assert.rejects(verify(h+'.'+p+'.'+b.toString('base64url'),jwks,expected,now));});
test('reject ambiguous keys',async()=>assert.rejects(verify(await token(),{keys:[jwk,jwk]},expected,now)));

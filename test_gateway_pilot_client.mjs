import {test} from 'node:test';
import assert from 'node:assert/strict';
import {validateEndpoint,digest,pilot} from './gateway_pilot_client.mjs';
const lease='12345678-1234-1234-1234-123456789abc';
const ok=body=>({status:200,body});
function fixture(override={}){let n=0;return async(body,auth)=>{n++;if(n in override)return override[n];if(auth===null||auth==='invalid')return {status:401};if(body.action==='claim')return ok({state:'RUNNING',lease});if(body.digest!==digest(lease))return ok({state:'REJECTED'});return ok({state:'DONE',replay:n===7});};}
test('fresh synthetic flow',async()=>assert.equal(await pilot(fixture()),'FRESH_COMPLETION'));
test('already complete is not fresh',async()=>assert.equal(await pilot(fixture({3:ok({state:'DONE'})})),'ALREADY_DONE'));
for(const [name,step,value] of [['anonymous',1,ok({})],['invalid bearer',2,ok({})],['claim failure',3,{status:500}],['bad lease',3,ok({state:'RUNNING',lease:'bad'})],['duplicate',4,ok({state:'RUNNING',lease:'wrong'})],['bad result',5,ok({state:'DONE'})],['completion',6,ok({state:'DONE',replay:true})],['replay',7,ok({state:'DONE',replay:false})]])test('reject '+name,async()=>assert.rejects(pilot(fixture({[step]:value}))));
const endpoint='https://abcdefghijklmnopqrst.supabase.co/functions/v1/scimed-original-gateway-pilot';
test('fixed HTTPS endpoint',()=>assert.equal(validateEndpoint(endpoint).href,endpoint));
for(const v of ['http://abcdefghijklmnopqrst.supabase.co/functions/v1/scimed-original-gateway-pilot',endpoint+'?x=1',endpoint+'/x',endpoint.replace('supabase.co','supabase.co.evil.invalid'),endpoint.replace('https://','https://foo@')])test('reject endpoint '+v,()=>assert.throws(()=>validateEndpoint(v)));

"""Persistent append-only discovery observations; no automatic trust or gate promotion."""
import hashlib, json, sqlite3, ipaddress, re
from urllib.parse import urlsplit

def canonical(v): return json.dumps(v,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
def digest(v): return hashlib.sha256(canonical(v).encode()).hexdigest()

def host_of(url):
    try:
        if not isinstance(url,str) or any(ord(c)<32 for c in url):return None
        p=urlsplit(url);h=p.hostname
        if p.scheme not in ('https','http') or not h or p.username or p.password or p.port not in (None,443,80):return None
        h=h.rstrip('.').lower()
        try:ipaddress.ip_address(h);return None
        except ValueError:pass
        if len(h)>253 or not re.fullmatch(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z][a-z0-9-]{1,62}',h) or h.endswith(('.local','.localhost','.internal','.test','.invalid')):return None
        return h
    except (ValueError,TypeError):return None

def record(db_path,campaign,run_id,reports):
    if not all(isinstance(v,str) and v.strip() and len(v)<=200 for v in (campaign,run_id)):raise ValueError('missing campaign/run identity')
    if not isinstance(reports,list):raise ValueError('invalid reports')
    new=0;new_hosts=0
    with sqlite3.connect(db_path,timeout=15) as db:
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('CREATE TABLE IF NOT EXISTS discovery_runs (campaign TEXT,run_id TEXT,payload_hash TEXT NOT NULL,PRIMARY KEY(campaign,run_id))')
        db.execute('CREATE TABLE IF NOT EXISTS source_leads (host TEXT PRIMARY KEY, status TEXT NOT NULL CHECK(status=\'UNVERIFIED_SOURCE_LEAD\'), automatic_fetch INTEGER NOT NULL CHECK(automatic_fetch=0))')
        db.execute('CREATE TABLE IF NOT EXISTS observations (id TEXT PRIMARY KEY,campaign TEXT,run_id TEXT,source TEXT NOT NULL,host TEXT NOT NULL REFERENCES source_leads(host),record_json TEXT NOT NULL,FOREIGN KEY(campaign,run_id) REFERENCES discovery_runs(campaign,run_id))')
        db.execute('BEGIN IMMEDIATE')
        ph=digest(reports);existing=db.execute('SELECT payload_hash FROM discovery_runs WHERE campaign=? AND run_id=?',(campaign,run_id)).fetchone()
        if existing:
            if existing[0]!=ph:raise ValueError('conflicting replay for run identity')
            return dict(new_observations=0,new_hosts=0,status='ALREADY_RECORDED')
        db.execute('INSERT INTO discovery_runs VALUES (?,?,?)',(campaign,run_id,ph))
        for r in reports:
            if not isinstance(r.get('source'),str) or not isinstance(r.get('leads'),list):raise ValueError('invalid report')
            for lead in r['leads']:
                urls=[lead.get('landing_page')];extra=lead.get('instance_url_leads',[])
                if isinstance(extra,list):urls+=extra
                for h in sorted({h for url in urls if (h:=host_of(url))}):
                    new_hosts+=db.execute('INSERT OR IGNORE INTO source_leads VALUES (?,\'UNVERIFIED_SOURCE_LEAD\',0)',(h,)).rowcount
                    eid=digest([campaign,run_id,r['source'],h,lead])
                    new+=db.execute('INSERT OR IGNORE INTO observations VALUES (?,?,?,?,?,?)',(eid,campaign,run_id,r['source'],h,canonical(lead))).rowcount
    return dict(new_observations=new,new_hosts=new_hosts,status='RECORDED')

def summary(db_path,campaign=None):
    with sqlite3.connect(db_path) as db:
        q='SELECT host,count(*) FROM observations';args=()
        if campaign is not None:q+=' WHERE campaign=?';args=(campaign,)
        return [dict(host=h,observations=n,status='UNVERIFIED_SOURCE_LEAD',automatic_fetch=False) for h,n in db.execute(q+' GROUP BY host ORDER BY host',args)]

from __future__ import annotations
import json, os, sqlite3, uuid, hashlib
from pathlib import Path
from datetime import datetime, timezone
from cryptography.fernet import Fernet

BASE = Path(__file__).resolve().parent
ARCHIVE = Path(os.environ.get('EVAL_ARCHIVE_ROOT', BASE.parent / '评测资料库')).resolve()
SCOPE = ARCHIVE / '优惠核价评测'
DATA = Path(os.environ.get('EVAL_DATA_DIR', SCOPE / '平台数据')).resolve()

def now(): return datetime.now(timezone.utc).isoformat()
def ident(prefix): return prefix + '-' + uuid.uuid4().hex[:12]
def dumps(x): return json.dumps(x,ensure_ascii=False,sort_keys=True,allow_nan=False)
def sha(b): return hashlib.sha256(b).hexdigest()
def digest(x): return sha(dumps(x).encode())

def connect():
    con=sqlite3.connect(DATA/'platform.sqlite3',timeout=15)
    con.row_factory=sqlite3.Row
    con.execute('PRAGMA foreign_keys=ON');con.execute('PRAGMA busy_timeout=15000')
    return con

def init():
    DATA.mkdir(parents=True,exist_ok=True);os.chmod(DATA,0o700)
    for name in ('datasets','uploads','reports','backups'): (DATA/name).mkdir(exist_ok=True)
    key=DATA/'secrets.key'
    if not key.exists():
        fd=os.open(key,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
        with os.fdopen(fd,'wb') as f:f.write(Fernet.generate_key())
    with connect() as c:
        c.executescript('''
        PRAGMA journal_mode=WAL;
        CREATE TABLE IF NOT EXISTS cases(id TEXT PRIMARY KEY, task_id TEXT UNIQUE, title TEXT, platform TEXT, source TEXT, captured_at TEXT, date_basis TEXT, user_request TEXT, evidence TEXT, reference TEXT, recorded TEXT, historical TEXT, status TEXT, revision INTEGER, author TEXT, reviewer TEXT, updated_at TEXT);
        CREATE TABLE IF NOT EXISTS datasets(id TEXT PRIMARY KEY,name TEXT,manifest TEXT,case_revisions TEXT,created_at TEXT);
        CREATE TABLE IF NOT EXISTS models(id TEXT PRIMARY KEY,role TEXT,name TEXT,endpoint TEXT,model TEXT,secret TEXT,options TEXT,updated_at TEXT);
        CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY,name TEXT,dataset_id TEXT,state TEXT,snapshot TEXT,progress INTEGER,total INTEGER,error TEXT,created_at TEXT,updated_at TEXT,accepted TEXT);
        CREATE TABLE IF NOT EXISTS items(id TEXT PRIMARY KEY,run_id TEXT,case_id TEXT,arm TEXT,state TEXT,output TEXT,report TEXT,calls TEXT,error TEXT,UNIQUE(run_id,case_id,arm));
        CREATE TABLE IF NOT EXISTS issues(id TEXT PRIMARY KEY,item_id TEXT UNIQUE,run_id TEXT,case_id TEXT,kind TEXT,status TEXT,review TEXT,updated_at TEXT);
        CREATE TABLE IF NOT EXISTS audit(id INTEGER PRIMARY KEY,at TEXT,action TEXT,entity TEXT,details TEXT);
        ''')
        c.execute("UPDATE runs SET state='interrupted',error='服务中断；未自动重复付费调用，请检查已有结果后创建新运行',updated_at=? WHERE state IN ('running','cancelling')",(now(),))
        c.execute("UPDATE items SET state='interrupted',error='服务中断，调用结果不确定' WHERE state='running'")
    os.chmod(DATA/'platform.sqlite3',0o600)

def rows(sql,args=()):
    with connect() as c:return [dict(x) for x in c.execute(sql,args)]
def one(sql,args=()):
    r=rows(sql,args);return r[0] if r else None
def execute(sql,args=()):
    with connect() as c:return c.execute(sql,args).rowcount
def audit(action,entity,details=None):execute('INSERT INTO audit(at,action,entity,details) VALUES(?,?,?,?)',(now(),action,entity,dumps(details or {})))
def encode(value):return Fernet((DATA/'secrets.key').read_bytes()).encrypt(value.encode()).decode()
def decode(value):return Fernet((DATA/'secrets.key').read_bytes()).decrypt(value.encode()).decode()
def case(row):
    if not row:return None
    for k in ('evidence','reference','recorded','historical'):row[k]=json.loads(row[k] or ('[]' if k=='evidence' else '{}'))
    return row

"""Two-server channel management with preview, audit and compensating rollback."""
from contextlib import ExitStack,contextmanager
from datetime import datetime,timezone,timedelta
from pathlib import Path
import hashlib,json,re,secrets,sqlite3,threading,time,os,tempfile
from callbot_ssh import Remote,inspect_key,limit,changed,CONFIG,SSHStepError,connection_error

def stamp():return datetime.now(timezone(timedelta(hours=9))).isoformat(timespec='seconds')
def digest(raw):return hashlib.sha256(raw).hexdigest()
def atomic(path,raw):
    path.parent.mkdir(parents=True,exist_ok=True);name=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as stream:name=Path(stream.name);stream.write(raw)
        os.replace(name,path)
    finally:
        if name:name.unlink(missing_ok=True)

def servers(value):
    if not isinstance(value,list) or len(value)!=2:raise ValueError('서버는 정확히 2대를 등록하세요.')
    result=[]
    for i,s in enumerate(value):
        if not isinstance(s,dict):raise ValueError('서버 정보를 확인하세요.')
        host=s.get('host','').strip();user=s.get('user','').strip();name=s.get('name','서버 '+str(i+1)).strip();port=s.get('port',22)
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.:-]{0,252}',host) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,64}',user):raise ValueError('서버 주소·SSH 계정을 확인하세요.')
        if type(port)is not int or not 1<=port<=65535 or not name or len(name)>60:raise ValueError('서버 이름·포트를 확인하세요.')
        result.append({'name':name,'host':host,'port':port,'user':user})
    if (result[0]['host'],result[0]['port'])==(result[1]['host'],result[1]['port']):raise ValueError('서로 다른 서버 2대를 등록하세요.')
    if result[0]['name']==result[1]['name']:raise ValueError('두 서버 이름을 서로 다르게 입력하세요.')
    return result

def credentials(value,cfg):
    if not isinstance(value,list) or len(value)!=2:raise ValueError('두 서버의 접속 비밀번호를 입력하세요.')
    result=[]
    for row,server in zip(value,cfg):
        if not isinstance(row,dict):raise ValueError('접속 정보를 확인하세요.')
        ssh=row.get('ssh_password','');root=row.get('root_password','') or ssh
        if any(not isinstance(x,str) or not x or len(x)>512 or any(c in x for c in '\r\n\x00') for x in (ssh,root)):raise ValueError('비밀번호는 줄바꿈 없이 512자 이내로 입력하세요.')
        result.append({'ssh_password':ssh,'root_password':root})
    return result

class CallbotService:
    def __init__(self,root=None,remote_factory=Remote,key_inspector=inspect_key):
        self.root=Path(root or Path(__file__).resolve().parents[1]/'db');self.root.mkdir(parents=True,exist_ok=True)
        self.factory=remote_factory;self.inspector=key_inspector;self.lock=threading.Lock();self.busy=False;self.plans={};self.keys={}
        self.path=self.root/'callbot.sqlite3'
        with self.db() as db:
            db.executescript('CREATE TABLE IF NOT EXISTS settings(id INTEGER PRIMARY KEY,servers TEXT);CREATE TABLE IF NOT EXISTS history(id TEXT PRIMARY KEY,created_at TEXT,action TEXT,status TEXT,detail TEXT);CREATE TABLE IF NOT EXISTS snapshots(slot INTEGER PRIMARY KEY,value INTEGER,checked_at TEXT);')
            if db.execute("UPDATE history SET status='uncertain' WHERE status='running'").rowcount:db.execute('DELETE FROM snapshots')
        with self.db() as db:
            if not db.execute('SELECT 1 FROM settings').fetchone():
                source=Path(r'C:\Users\Admin\Downloads\nmp\CallbotManager_Windows_v3\servers.json')
                try:seed=servers(json.loads(source.read_text(encoding='utf-8-sig')).get('servers'))
                except (OSError,ValueError,TypeError):seed=[{'name':f'서버 {i+1}','host':'','port':22,'user':''} for i in range(2)]
                db.execute('INSERT INTO settings VALUES(1,?)',(json.dumps(seed,ensure_ascii=False),))
    @contextmanager
    def db(self):
        db=sqlite3.connect(self.path,timeout=20);db.row_factory=sqlite3.Row
        try:yield db;db.commit()
        except BaseException:db.rollback();raise
        finally:db.close()
    def config(self):
        with self.db() as db:return json.loads(db.execute('SELECT servers FROM settings WHERE id=1').fetchone()[0])
    def revision(self):return digest(json.dumps(self.config(),sort_keys=True).encode())
    def status(self,manage):
        with self.db() as db:
            history=[dict(r) for r in db.execute('SELECT * FROM history ORDER BY created_at DESC,rowid DESC LIMIT 30')]
            snapshots={r['slot']:dict(r) for r in db.execute('SELECT * FROM snapshots')}
        for row in history:row['detail']=json.loads(row['detail'])
        cfg=self.config()
        return {'can_manage':manage,'active':self.busy,'servers':[{**(s if manage else {'name':s['name']}),**snapshots.get(i,{})} for i,s in enumerate(cfg)],'history':history,'config_path':CONFIG,'password_saved':False}
    def record(self,action,status,detail,ident=None):
        ident=ident or secrets.token_hex(12)
        with self.db() as db:db.execute('INSERT INTO history VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,detail=excluded.detail',(ident,stamp(),action,status,json.dumps(detail,ensure_ascii=False)))
        return ident
    @contextmanager
    def operation(self):
        if not self.lock.acquire(blocking=False):raise ValueError('다른 채널 관리 작업이 진행 중입니다.')
        self.busy=True
        try:yield
        finally:self.busy=False;self.lock.release()
    def connect(self,cfg,creds,stack):
        handles=[]
        for server,secret in zip(cfg,creds):
            try:remote=self.factory(server,secret,self.root/'known_hosts')
            except Exception as error:raise connection_error(error,'SSH 접속').for_server(server['name']) from None
            stack.callback(remote.close);handles.append(remote)
        return handles
    def read_servers(self,cfg,remotes):
        contents=[]
        for server,remote in zip(cfg,remotes):
            try:contents.append(remote.read())
            except Exception as error:raise connection_error(error,'설정 파일 조회').for_server(server['name']) from None
        return contents
    def snapshot(self,contents):
        with self.db() as db:
            for i,raw in enumerate(contents):db.execute('INSERT OR REPLACE INTO snapshots VALUES(?,?,?)',(i,limit(raw),stamp()))
    def post(self,action,body,manage,owner):
        if not manage:raise PermissionError('서버 PC 관리자만 SSH 연결 및 채널수 변경을 사용할 수 있습니다.')
        if not isinstance(body,dict):raise ValueError('요청 형식을 확인하세요.')
        with self.operation():
            if action=='settings':
                value=servers(body.get('servers'))
                with self.db() as db:db.execute('UPDATE settings SET servers=? WHERE id=1',(json.dumps(value,ensure_ascii=False),))
                self.plans.clear();self.keys.clear();return {'message':'서버 정보를 저장했습니다. 비밀번호는 저장하지 않습니다.'}
            cfg=servers(self.config())
            if action=='host-key':
                slot=body.get('slot')
                if type(slot)is not int or slot not in (0,1):raise ValueError('서버를 선택하세요.')
                key=self.inspector(cfg[slot]);token=secrets.token_hex(24)
                self.keys[token]={'slot':slot,'key':key,'owner':owner,'revision':self.revision(),'expires':time.monotonic()+600}
                return {'token':token,'slot':slot,'fingerprint':key['fingerprint'],'type':key['type']}
            if action=='trust-key':
                item=self.keys.pop(body.get('token',''),None)
                if not item or item['owner']!=owner or item['expires']<time.monotonic() or item['revision']!=self.revision() or body.get('fingerprint')!=item['key']['fingerprint']:raise ValueError('서버 지문을 다시 확인하세요.')
                import paramiko
                host=cfg[item['slot']];key=paramiko.PKey.from_type_string(item['key']['type'],__import__('base64').b64decode(item['key']['key']))
                path=self.root/'known_hosts';keys=paramiko.HostKeys()
                if path.exists():keys.load(str(path))
                keys.add(host['host'] if host['port']==22 else '['+host['host']+']:'+str(host['port']),key.get_name(),key)
                name=None
                try:
                    with tempfile.NamedTemporaryFile(dir=self.root,delete=False) as stream:name=Path(stream.name)
                    keys.save(str(name));os.replace(name,path)
                finally:
                    if name:name.unlink(missing_ok=True)
                return {'message':'확인한 SSH 서버 지문을 등록했습니다.'}
            if action not in ('check','preview','apply'):raise ValueError('지원하지 않는 작업입니다.')
            creds=credentials(body.get('credentials'),cfg)
            if action=='apply':return self.apply(body,cfg,creds,owner)
            try:
                with ExitStack() as stack:
                    remotes=self.connect(cfg,creds,stack);contents=self.read_servers(cfg,remotes)
                self.snapshot(contents)
                if action=='check':
                    self.record('조회','complete',[{'server':s['name'],'value':limit(raw)} for s,raw in zip(cfg,contents)])
                    return {'message':'두 서버의 현재 채널수를 확인했습니다.','values':[limit(x) for x in contents]}
                value=body.get('value')
                if type(value)is not int or not 0<=value<=2147483647:raise ValueError('새 채널수는 0~2,147,483,647 사이 정수로 입력하세요.')
                token=secrets.token_hex(24);self.plans={k:v for k,v in self.plans.items() if v['expires']>time.monotonic()}
                self.plans[token]={'owner':owner,'revision':self.revision(),'expires':time.monotonic()+300,'before':contents,'value':value}
                return {'plan':token,'expires_seconds':300,'servers':[{'name':s['name'],'before':limit(raw),'after':value} for s,raw in zip(cfg,contents)]}
            except Exception as error:
                self.record('조회' if action=='check' else '변경 미리보기','failed',{'message':friendly(error),'server':getattr(error,'server',None),'stage':getattr(error,'stage','요청 확인'),'code':getattr(error,'code','request_failed'),'error_type':type(error).__name__});raise
    def apply(self,body,cfg,creds,owner):
        plan=self.plans.pop(body.get('plan',''),None)
        if not plan or plan['owner']!=owner or plan['expires']<time.monotonic() or plan['revision']!=self.revision():raise ValueError('변경 미리보기가 만료되었거나 서버 정보가 달라졌습니다. 다시 확인하세요.')
        ident=self.record('채널수 변경','running',{'value':plan['value']});attempted=[];details=[];status='failed'
        try:
            with ExitStack() as stack:
                remotes=self.connect(cfg,creds,stack)
                current=self.read_servers(cfg,remotes)
                if any(digest(a)!=digest(b) for a,b in zip(current,plan['before'])):raise ValueError('미리보기 후 서버 설정이 변경됐습니다. 다시 조회하세요.')
                targets=[changed(raw,plan['value']) for raw in current]
                try:
                    for i,remote in enumerate(remotes):
                        backup=CONFIG+'.bak.'+datetime.now().strftime('%Y%m%d_%H%M%S')+'.'+ident
                        attempted.append((i,backup));details.append({'server':cfg[i]['name'],'before':limit(current[i]),'after':plan['value'],'backup':backup,'status':'applying'})
                        remote.install(targets[i],digest(current[i]),backup);remote.reload()
                        if remote.read()!=targets[i]:raise ValueError('변경된 설정의 재검증에 실패했습니다.')
                        details[-1]['status']='applied'
                    self.snapshot(targets);status='complete'
                except BaseException:
                    for i,backup in reversed(attempted):
                        detail=next(x for x in details if x['server']==cfg[i]['name'])
                        try:remotes[i].restore(backup,digest(current[i]),digest(targets[i]));detail['status']='rolled_back'
                        except Exception:detail['status']='rollback_failed'
                    status='rollback_failed' if any(x['status']=='rollback_failed' for x in details) else 'rolled_back'
                    raise
        except Exception as error:
            if status=='rollback_failed':
                with self.db() as db:
                    for i,_ in attempted:db.execute('DELETE FROM snapshots WHERE slot=?',(i,))
            self.record('채널수 변경',status,{'servers':details,'message':'변경에 실패했습니다. 서버별 적용·복구 상태를 확인하세요.'},ident)
            raise ValueError('채널수 변경에 실패했습니다. '+('자동 복구 확인이 필요합니다. 변경 이력을 확인하세요.' if status=='rollback_failed' else '기존 설정으로 복구했습니다.' if status=='rolled_back' else '적용 전 확인 단계에서 중단됐습니다.')) from None
        self.record('채널수 변경',status,{'servers':details},ident)
        return {'message':'두 서버의 채널수를 변경하고 Asterisk 적용·재검증을 완료했습니다.','servers':details}

def friendly(error):
    if isinstance(error,(ValueError,PermissionError)):return str(error)
    name=type(error).__name__
    if name=='AuthenticationException':return 'SSH 인증에 실패했습니다. 계정·비밀번호를 확인하세요.'
    if name=='BadHostKeyException':return '등록된 SSH 서버 지문과 다릅니다. 서버 담당자에게 확인하세요.'
    if name in ('SSHException','NoValidConnectionsError','TimeoutError','OSError'):return 'SSH 연결·서버 지문 등록·네트워크 상태를 확인하세요.'
    return '채널 관리 작업에 실패했습니다. 연결 설정과 실행 이력을 확인하세요.'

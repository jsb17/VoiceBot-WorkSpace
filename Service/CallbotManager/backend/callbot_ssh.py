"""Fixed-purpose SSH adapter. Credentials are used in memory only."""
import base64,hashlib,re,secrets,shlex,time
from pathlib import Path

CONFIG='/etc/asterisk/extensions.conf'
LINE=re.compile(rb'(?m)^([ \t]*SAAS_CALLBOT_LIMIT[ \t]*=[ \t]*)([0-9]+)([ \t]*(?:;[^\r\n]*)?)(\r?)$')

class SSHStepError(ValueError):
    """A safe diagnostic: never contains a password or raw terminal output."""
    def __init__(self,stage,message,code='ssh_error',server=None):
        self.stage=stage;self.safe_message=message;self.code=code;self.server=server
        super().__init__((str(server)+' · ' if server else '')+stage+': '+message)
    def for_server(self,server):return SSHStepError(self.stage,self.safe_message,self.code,server)

def connection_error(error,stage):
    if isinstance(error,SSHStepError):return error
    name=type(error).__name__
    if name=='BadAuthenticationType':return SSHStepError('SSH 인증','서버가 현재 비밀번호 인증 방식을 허용하지 않습니다. 서버 담당자에게 인증 방식을 확인하세요.','ssh_auth_method')
    if name=='AuthenticationException':return SSHStepError('SSH 인증','SSH 계정의 비밀번호를 확인하세요. root 비밀번호와는 별도입니다.','ssh_auth')
    if name=='BadHostKeyException':return SSHStepError('서버 지문 확인','등록된 지문과 현재 서버의 지문이 다릅니다. 서버 담당자에게 확인하세요.','host_key_mismatch')
    if name=='SSHException' and 'not found in known_hosts' in str(error):return SSHStepError('서버 지문 확인','이 주소·포트의 서버 지문을 먼저 확인·등록하세요.','host_key_missing')
    if name in ('TimeoutError','socket.timeout'):return SSHStepError(stage,'연결 또는 인증 응답 시간이 초과되었습니다.','ssh_timeout')
    if name in ('NoValidConnectionsError','ConnectionRefusedError','ConnectionResetError','OSError','gaierror'):return SSHStepError('SSH 접속','서버 주소·포트·네트워크 연결을 확인하세요.','ssh_network')
    if stage=='서버 지문 파일 읽기':return SSHStepError(stage,'등록된 known_hosts 파일을 읽지 못했습니다. 서버 PC의 파일 권한·형식을 확인하세요.','host_key_file')
    return SSHStepError(stage,'SSH 연결 또는 명령 처리에 실패했습니다. 오류 종류: '+name,'ssh_unexpected')

def limit(content):
    found=list(LINE.finditer(content))
    if len(found)!=1:raise ValueError('활성 SAAS_CALLBOT_LIMIT 항목이 정확히 1개인 설정만 변경할 수 있습니다.')
    return int(found[0][2])

def changed(content,value):
    limit(content)
    return LINE.sub(lambda m:m[1]+str(value).encode()+m[3]+m[4],content,count=1)

def fingerprint(key):return 'SHA256:'+base64.b64encode(hashlib.sha256(key.asbytes()).digest()).decode().rstrip('=')

def inspect_key(server):
    import paramiko,socket
    sock=socket.create_connection((server['host'],server['port']),timeout=8);transport=paramiko.Transport(sock)
    try:
        transport.start_client(timeout=10);key=transport.get_remote_server_key()
        return {'type':key.get_name(),'key':key.get_base64(),'fingerprint':fingerprint(key)}
    finally:transport.close();sock.close()

class Remote:
    def __init__(self,server,credentials,known_hosts):
        import paramiko
        self.server=server;self.credentials=credentials;self.client=paramiko.SSHClient()
        self.client.set_missing_host_key_policy(paramiko.RejectPolicy())
        stage='서버 지문 파일 읽기'
        try:
            system=Path.home()/'.ssh/known_hosts'
            if system.is_file():self.client.load_system_host_keys(str(system))
            if Path(known_hosts).is_file():self.client.load_host_keys(str(known_hosts))
            stage='SSH 접속'
            self.client.connect(server['host'],port=server['port'],username=server['user'],password=credentials['ssh_password'],timeout=10,banner_timeout=15,auth_timeout=15,channel_timeout=15,allow_agent=False,look_for_keys=False)
            stage='root 권한 전환'
            if self.run('id -u',stage=stage).strip()!=b'0':raise SSHStepError(stage,'접속 후 UID가 root(0)인지 확인하지 못했습니다.','root_uid')
        except Exception as error:self.client.close();raise connection_error(error,stage) from None
        except BaseException:self.client.close();raise
    def close(self):self.client.close()
    def run(self,command,timeout=45,stage='SSH 명령 실행'):
        marker='VB_'+secrets.token_hex(16);begin=marker+'_BEGIN';end=marker+'_END'
        script="printf '\\n"+begin+"\\n'; "+command+"; _vb_rc=$?; printf '\\n"+end+":%s\\n' \"$_vb_rc\""
        root=self.server['user']=='root'
        cmd=script if root else 'su - root -c '+shlex.quote(script)
        try:stdin,stdout,stderr=self.client.exec_command(cmd,timeout=timeout,get_pty=not root)
        except Exception as error:raise connection_error(error,stage) from None
        channel=stdout.channel;data=b'';sent=False;deadline=time.monotonic()+timeout
        try:
            while time.monotonic()<deadline:
                if channel.recv_ready():data+=channel.recv(65536)
                if channel.recv_stderr_ready():channel.recv_stderr(65536) # Never expose raw terminal errors.
                if len(data)>16*1024**2:raise ValueError('SSH 응답이 제한 크기를 초과했습니다.')
                prompt=data.decode('utf-8',errors='ignore')
                if not root and re.search(r'new password|retype.*password|password.*expired|새\s*(?:암호|비밀번호)',prompt,re.I):raise SSHStepError('root 권한 전환','서버가 비밀번호 변경을 요구합니다. 서버에 직접 접속해 처리하세요.','root_password_change')
                if not root and not sent and re.search(r'(?im)^\s*(?:su:\s*)?(?:password(?:\s+for\s+[^:\r\n]{1,80})?|비밀번호|암호)\s*:',prompt):
                    channel.sendall((self.credentials['root_password']+'\n').encode());sent=True
                match=re.search(rb'(?:\r?\n)'+end.encode()+rb':(\d+)\r?\n',data)
                if match:
                    start=data.find((begin+'\r\n').encode())
                    if start<0:start=data.find((begin+'\n').encode())
                    if start<0:raise ValueError('SSH 응답 시작을 확인하지 못했습니다.')
                    payload=data[start+len(begin):match.start()].lstrip(b'\r\n')
                    if int(match[1])!=0:
                        error=SSHStepError(stage,'서버 명령이 실패했습니다. 종료 코드 '+str(int(match[1])),'command_failed');error.exit_code=int(match[1]);raise error
                    return payload
                if channel.exit_status_ready() and not channel.recv_ready():break
                time.sleep(.03)
            if not root and not sent:raise SSHStepError('root 권한 전환','su의 비밀번호 입력 요청을 확인하지 못했습니다. su 실행 허용·추가 인증 여부를 확인하세요.','root_prompt')
            if not root and sent:raise SSHStepError(stage,'root 권한 전환 또는 명령 완료를 확인하지 못했습니다. 별도 root 비밀번호와 su 허용 여부를 확인하세요.','root_response')
            raise SSHStepError(stage,'명령 완료 응답을 확인하지 못했습니다.','command_response')
        except SSHStepError:raise
        except Exception as error:raise connection_error(error,stage) from None
        finally:channel.close()
    def read(self):
        path=shlex.quote(CONFIG)
        try:raw=self.run(f'if ! test -f {path}; then exit 41; fi; if test -L {path}; then exit 42; fi; if ! test -r {path}; then exit 43; fi; base64 -- {path}',stage='설정 파일 읽기')
        except SSHStepError as error:
            causes={41:('대상 설정 파일이 없거나 일반 파일이 아닙니다: '+CONFIG,'config_missing'),42:('대상 설정 파일이 심볼릭 링크입니다. 실제 설정 파일 경로 확인이 필요합니다.','config_symlink'),43:('대상 설정 파일의 읽기 권한이 없습니다.','config_permission')}
            if getattr(error,'exit_code',None) in causes:
                message,code=causes[error.exit_code];raise SSHStepError('설정 파일 읽기',message,code) from None
            raise
        try:content=base64.b64decode(b''.join(raw.split()),validate=True)
        except ValueError:raise SSHStepError('설정 파일 읽기','설정 파일 응답을 해석하지 못했습니다. 원문은 로그에 저장하지 않습니다.','config_encoding') from None
        if len(content)>8*1024**2:raise ValueError('설정 파일이 8MB를 초과했습니다.')
        try:limit(content)
        except ValueError as error:raise SSHStepError('설정 항목 확인',str(error),'config_format') from None
        return content
    def install(self,content,expected_hash,backup):
        upload='/tmp/.voicebot-channel-'+secrets.token_hex(24)
        sftp=self.client.open_sftp()
        try:
            with sftp.open(upload,'wx') as stream:
                sftp.chmod(upload,0o600);stream.write(content)
            self._install_uploaded(upload,hashlib.sha256(content).hexdigest(),expected_hash,backup)
        finally:
            try:sftp.remove(upload)
            except OSError:pass
            sftp.close()
    def _install_uploaded(self,upload,new_hash,expected_hash,backup):
        p=shlex.quote(CONFIG);b=shlex.quote(backup);u=shlex.quote(upload)
        # Backup, compare-before-write and rename keep permissions and the original bytes.
        script=f'''(
set -eu
lock=/etc/asterisk/.voicebot-channel.lock
mkdir "$lock"
tmp=''
trap 'test -z "$tmp" || rm -f -- "$tmp"; rmdir "$lock"' EXIT
test ! -L {p}
test ! -L {u}
test "$(sha256sum -- {u} | cut -d ' ' -f1)" = {shlex.quote(new_hash)}
test "$(sha256sum -- {p} | cut -d ' ' -f1)" = {shlex.quote(expected_hash)}
test ! -e {b}
cp -a -- {p} {b}
tmp=$(mktemp /etc/asterisk/.voicebot-channel.XXXXXX)
cp -a -- {p} "$tmp"
cat -- {u} > "$tmp"
mv -f -- "$tmp" {p}
tmp=''
)'''
        self.run(script)
    def reload(self):
        response=self.run('asterisk -rx '+shlex.quote('dialplan reload'))
        text=response.decode('utf-8',errors='replace')
        if re.search(r'error|failed|unable|not found|no such',text,re.I):raise ValueError('Asterisk dialplan reload 응답이 오류입니다.')
        if not re.search(r'reload',text,re.I):raise ValueError('Asterisk 적용 완료 응답을 확인하지 못했습니다.')
    def restore(self,backup,original_hash,changed_hash):
        current=hashlib.sha256(self.read()).hexdigest()
        if current not in (original_hash,changed_hash):raise ValueError('다른 작업의 변경이 있어 자동 복구를 중지했습니다.')
        if current!=original_hash:
            p=shlex.quote(CONFIG);b=shlex.quote(backup)
            self.run(f'''(
set -eu
lock=/etc/asterisk/.voicebot-channel.lock
mkdir "$lock"
tmp=''
trap 'test -z "$tmp" || rm -f -- "$tmp"; rmdir "$lock"' EXIT
 test "$(sha256sum -- {p} | cut -d ' ' -f1)" = {shlex.quote(changed_hash)}
 test "$(sha256sum -- {b} | cut -d ' ' -f1)" = {shlex.quote(original_hash)}
 tmp=$(mktemp /etc/asterisk/.voicebot-restore.XXXXXX)
 cp -a -- {b} "$tmp"
 mv -f -- "$tmp" {p}
 tmp=''
)''')
        self.reload()
        if hashlib.sha256(self.read()).hexdigest()!=original_hash:raise ValueError('백업 복구 검증에 실패했습니다.')

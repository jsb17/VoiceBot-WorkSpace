"""Browser adapter for the unchanged local STT detection and document engines."""
from pathlib import Path, PurePosixPath
from copy import deepcopy
import base64
import hashlib
import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import threading
import time
import zipfile
from urllib.parse import quote

from guard import VERSION
from guard.engine import scan, fingerprint, duplicate_checks, matches_for, validate_rule
from guard.files import SAMPLE, read_records, batch_scan, export_results, save_template
from guard.storage import Store, atomic_json, protect, now
from guard.rules import SOURCES
from guard.masking import STYLES, spans_for
from guard.documents import scan_folder, load_folder_result, OUTPUT_MARKER, SUPPORTED
from guard.screen_copy import BATCH_GUIDE, LIMITS_GUIDE, SCREEN_GUIDE, START_GUIDE
from guard.simulation import Simulation, SCENARIOS, STEPS, NARRATION, LIMITS, PURPOSE, OVERVIEW, GUIDE

IDENT = re.compile(r'^[a-f0-9]{32}$')
MAX_UPLOAD = 100 * 1024 * 1024


class PrivacyError(ValueError):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def protected_write(path, value):
    atomic_json(path, {'data': base64.b64encode(protect(json.dumps(value, ensure_ascii=False).encode())).decode()})


def protected_read(path):
    envelope = json.loads(path.read_text(encoding='utf-8'))
    return json.loads(protect(base64.b64decode(envelope['data']), True))


def remove_owned(path, root):
    path, root = path.resolve(), root.resolve()
    if path == root or not path.is_relative_to(root):
        raise PrivacyError('작업 폴더 범위를 확인할 수 없습니다.')
    if path.exists():
        shutil.rmtree(path)


class PrivacyService:
    def __init__(self, root=None):
        self.root = Path(root or os.getenv('STT_PRIVACY_DATA_DIR') or Path(__file__).parents[1] / 'db').resolve()
        if os.name == 'nt' and not str(self.root).startswith('\\\\?\\'):
            self.root = Path('\\\\?\\' + str(self.root))
        self.store = Store(self.root)
        self.lock = threading.RLock()
        self.archive_lock = threading.Lock()
        self.upload_lock = threading.RLock()
        self.jobs = {}
        self.uploads = {}
        self.simulations = {}

    def owner_root(self, owner):
        # Persistent browser cookie, never a user-selected server path.
        folder = self.root / 'clients' / hashlib.sha256(owner.encode()).hexdigest()[:32]
        folder.mkdir(parents=True, exist_ok=True)
        return folder

    def job_root(self, owner, ident):
        if not isinstance(ident, str) or not IDENT.fullmatch(ident):
            raise PrivacyError('작업 번호를 확인하세요.', 404)
        return self.owner_root(owner) / 'jobs' / ident

    def save(self, owner, job):
        folder = self.job_root(owner, job['id'])
        atomic_json(folder / 'job.json', {key: value for key, value in job.items() if key not in ('cancel', 'owner')})

    def job(self, owner, ident):
        with self.lock:
            value = self.jobs.get(ident)
            if value:
                if value['owner'] != owner:
                    raise PrivacyError('작업을 찾을 수 없습니다.', 404)
                return value
            folder = self.job_root(owner, ident)
            if not (folder / 'job.json').is_file():
                raise PrivacyError('작업을 찾을 수 없습니다.', 404)
            value = json.loads((folder / 'job.json').read_text(encoding='utf-8'))
            value.update(owner=owner, cancel=threading.Event())
            if value['status'] in ('running', 'waiting'):
                value.update(status='failed', error='서버 재시작으로 작업이 중단되었습니다. 새 작업을 실행하세요.')
                self.save(owner, value)
            self.jobs[ident] = value
            return value

    def public_job(self, job):
        return {key: value for key, value in job.items() if key not in ('cancel', 'owner')}

    def list_jobs(self, owner):
        base = self.owner_root(owner) / 'jobs'
        records = []
        for path in base.glob('*/job.json'):
            records.append(self.public_job(self.job(owner, path.parent.name)))
        return sorted(records, key=lambda item: item['started_at'], reverse=True)

    def create(self, owner, kind):
        with self.lock:
            if any(j['owner'] == owner and j['status'] == 'running' for j in self.jobs.values()):
                raise PrivacyError('진행 중인 작업을 완료하거나 취소해 주세요.', 409)
            if sum(j['status'] == 'running' for j in self.jobs.values()) >= 4:
                raise PrivacyError('다른 문서를 처리 중입니다. 잠시 후 다시 시도하세요.', 429)
            ident = secrets.token_hex(16)
            job = {'id': ident, 'owner': owner, 'kind': kind, 'status': 'running', 'started_at': now(),
                   'progress': 0, 'total': 0, 'phase': '검사 준비', 'error': '', 'cancel': threading.Event()}
            self.jobs[ident] = job
            (self.job_root(owner, ident) / 'artifacts').mkdir(parents=True)
            self.save(owner, job)
            return job

    def result(self, owner, ident):
        self.job(owner, ident)
        path = self.job_root(owner, ident) / 'result.protected.json'
        return protected_read(path) if path.exists() else None

    def finish(self, owner, job, result):
        with self.lock:
            protected_write(self.job_root(owner, job['id']) / 'result.protected.json', result)
            report=result.get('report')
            count=len(result['results']) if isinstance(result.get('results'),list) else report.get('total') if isinstance(report,dict) else None
            if isinstance(count,int):job['result_count']=count
            job.update(status='cancelled' if job['cancel'].is_set() else 'complete', completed_at=now(), phase='처리 완료')
            self.save(owner, job)

    def launch(self, owner, job, work, cleanup=None):
        def run():
            try:
                self.finish(owner, job, work())
            except InterruptedError:
                job.update(status='cancelled', phase='취소 완료', error='사용자가 작업을 취소했습니다.')
                self.save(owner, job)
            except Exception as error:
                # Source text and file contents are never sent to server logs.
                message = str(error) if isinstance(error, (ValueError, PermissionError)) else '파일 처리에 실패했습니다. 형식·잠금·지원 범위를 확인하세요.'
                job.update(status='failed', phase='처리 실패', error=message[:800])
                self.save(owner, job)
                print('[stt-privacy] job_failed kind=' + job['kind'] + ' type=' + type(error).__name__, flush=True)
            finally:
                if cleanup:
                    cleanup()
        threading.Thread(target=run, daemon=True, name='stt-' + job['kind']).start()
        return self.public_job(job)

    def start_upload(self, owner, kind='folder'):
        with self.lock:
            # Remove abandoned uploads from this browser after 24 hours.
            base = self.owner_root(owner) / 'uploads'
            base.mkdir(exist_ok=True)
            for path in base.iterdir():
                if path.is_dir() and time.time() - path.stat().st_mtime > 86400:
                    remove_owned(path, base)
            ident = secrets.token_hex(16)
            (base / ident).mkdir()
            self.uploads[ident] = {'owner': owner, 'count': 0, 'size': 0, 'sealed': False, 'limit': 2005 if kind == 'import' else 500}
            return {'id': ident}

    def upload_folder(self, owner, ident, seal=False):
        with self.lock:
            item = self.uploads.get(ident)
            if not item or item['owner'] != owner or item['sealed']:
                raise PrivacyError('파일 선택 연결이 만료됐습니다. 파일을 다시 선택해 주세요.', 404)
            if seal:
                item['sealed'] = True
            return self.owner_root(owner) / 'uploads' / ident

    def upload_file(self, owner, ident, name, length, stream):
        normalized = name.replace('\\', '/')
        pieces = PurePosixPath(normalized)
        if not normalized or pieces.is_absolute() or any(p in ('', '.', '..') or ':' in p for p in normalized.split('/')) or len(normalized) > 4096:
            raise PrivacyError('파일의 상대 경로를 확인해 주세요.')
        if not 0 <= length <= MAX_UPLOAD:
            raise PrivacyError('파일 하나는 최대 100MB까지 업로드할 수 있습니다.', 413)
        with self.upload_lock:
            folder = self.upload_folder(owner, ident)
            info = self.uploads[ident]
            if info['count'] >= info['limit'] or info['size'] + length > 5 * 1024**3:
                raise PrivacyError('한 번에 최대 500개·총 5GB까지 선택할 수 있습니다.', 413)
            if shutil.disk_usage(folder).free < length * 3 + 100 * 1024**2:
                raise PrivacyError('서버의 문서 처리 공간이 부족합니다.', 507)
            path = folder.joinpath(*pieces.parts)
            if not path.resolve().is_relative_to(folder.resolve()) or path.exists():
                raise PrivacyError('중복 파일 또는 잘못된 파일 경로입니다.')
            path.parent.mkdir(parents=True, exist_ok=True)
            try:
                with path.open('xb') as target:
                    remaining = length
                    while remaining:
                        chunk = stream.read(min(1024 * 1024, remaining))
                        if not chunk:
                            raise PrivacyError('업로드가 중단됐습니다. 다시 선택해 주세요.')
                        target.write(chunk)
                        remaining -= len(chunk)
            except BaseException:
                path.unlink(missing_ok=True)
                raise
            info['count'] += 1
            info['size'] += length
        return {'ok': True, 'count': info['count']}

    def cleanup_upload(self, owner, ident):
        with self.upload_lock, self.lock:
            folder = self.owner_root(owner) / 'uploads' / ident
            remove_owned(folder, self.owner_root(owner) / 'uploads')
            self.uploads.pop(ident, None)

    def inspect(self, owner, body, kind, local=False):
        if not local:raise PrivacyError('직원은 배포용 프로그램을 내려받아 본인 PC에서 검사하세요.',403)
        if body.get('upload_id'):raise PrivacyError('파일 업로드 기능은 사용하지 않습니다.',403)
        rules = self.store.snapshot()
        upload_id = None
        source = None
        if kind == 'single':
            text = body.get('text', '')
            if not isinstance(text, str) or not text.strip() or len(text) > 100000:
                raise PrivacyError('검사할 내용을 1~100,000자로 입력하세요.')
        elif upload_id:
            source = self.upload_folder(owner, upload_id)
        elif kind in ('folder', 'import', 'batch') and local:
            source = Path(body.get('source', '')).resolve()
            if not body.get('source') or not (source.is_dir() or source.is_file() and kind in ('folder','batch')):
                raise PrivacyError('서버 PC의 문서 폴더를 확인하세요.')
        else:
            raise PrivacyError('검사할 파일 또는 폴더를 선택하세요.')
        if upload_id and kind == 'folder':
            children = list(source.iterdir())
            if len(children) == 1 and children[0].is_dir():
                source = children[0]
        job = self.create(owner, kind)
        if upload_id:
            self.upload_folder(owner, upload_id, seal=True)
        artifacts = self.job_root(owner, job['id']) / 'artifacts'
        cancel = job['cancel']
        def progress(i, n):
            job.update(progress=i, total=n, phase=f'{i:,} / {n:,} 처리 중')
        def work():
            if kind == 'single':
                result = scan(text, rules, cancel).safe_dict()
                result.update(index=1, source_row=1)
                self.store.audit('직접 검사', count=1, findings=len(result['findings']), rules_version=fingerprint(rules))
                return {'results': [result], 'source_text': text, 'notes': [], 'rules_version': fingerprint(rules)}
            if kind == 'batch':
                files = [source] if source.is_file() else [p for p in source.rglob('*') if p.is_file()]
                if len(files) != 1:
                    raise PrivacyError('템플릿 파일은 한 개씩 선택하세요.')
                records, notes = read_records(files[0])
                results = batch_scan(records, rules, progress, cancel)
                self.store.audit('파일 검사', count=len(results), findings=sum(len(r['findings']) for r in results), rules_version=fingerprint(rules))
                return {'results': results, 'notes': notes, 'rules_version': fingerprint(rules)}
            if kind == 'folder':
                for key in ('recursive', 'first_row_header'):
                    if key in body and not isinstance(body[key], bool):
                        raise PrivacyError('문서 검사 옵션을 확인하세요.')
                output = artifacts
                if local and not upload_id and body.get('output'):
                    output = Path(body['output'])
                    if not output.is_absolute():
                        raise PrivacyError('결과 폴더는 전체 경로로 입력하세요.')
                if source.is_file():
                    local_input=self.job_root(owner,job['id'])/'selected-file';local_input.mkdir()
                    shutil.copy2(source,local_input/source.name);scan_source=local_input
                else:scan_source=source
                try:
                    result = scan_folder(scan_source, output, rules, recursive=body.get('recursive', True),
                        first_row_header=body.get('first_row_header', True), extensions=SUPPORTED,
                        progress=progress, cancel=cancel, detail_progress=lambda message: job.update(phase=message))
                    if source.is_file():
                        result['mapping']={key:str(source) for key in result['mapping']}
                        from guard.documents import write_report
                        write_report(Path(result['folder']),result['report'],result['mapping'])
                finally:
                    if scan_source!=source:remove_owned(scan_source,self.job_root(owner,job['id']))
                # Browser uploads contain a common root folder. Keep paths relative to that selection.
                if upload_id:
                    result['mapping'] = {key: Path(value).relative_to(source).as_posix() for key, value in result['mapping'].items()}
                    from guard.documents import write_report
                    write_report(Path(result['folder']), result['report'], result['mapping'])
                self.store.audit('파일 검사', count=result['report']['total'], findings=sum(r.get('findings', 0) for r in result['report']['results']), rules_version=fingerprint(rules))
                if output != artifacts:
                    saved = artifacts / Path(result['folder']).name
                    shutil.copytree(result['folder'], saved)
                    result['folder'] = str(saved)
                result['folder'] = Path(result['folder']).relative_to(artifacts).as_posix()
                return result
            candidates = [source] if (source / '검사결과.json').is_file() else [p.parent for p in source.rglob('검사결과.json')]
            if len(candidates) != 1:
                raise PrivacyError('이전 검사 결과 폴더 한 개를 선택하세요.')
            result = load_folder_result(candidates[0])
            target = artifacts / '이전검사결과'
            target.mkdir()
            for file in candidates[0].iterdir():
                if file.is_file() and not file.is_symlink() and file.suffix.lower() in ('.txt', '.csv', '.json', '.docx', '.xlsx'):
                    shutil.copyfile(file, target / file.name)
            result['folder'] = target.name
            return result
        return self.launch(owner, job, work, (lambda: self.cleanup_upload(owner, upload_id)) if upload_id else None)

    def get(self, action, query, owner, local):
        value = lambda name, default='': query.get(name, [default])[0]
        if not local and action!='status':raise PrivacyError('웹 검사·이력·기준 관리는 서버 PC에서만 사용할 수 있습니다.',403)
        if action == 'status':
            rules = self.store.snapshot()
            return {'version': VERSION, 'admin_configured': bool(self.store.config.get('admin')), 'can_select_server_folder': local,'local_path_inputs':True,'installer_ready':(Path(__file__).resolve().parents[1]/'distribution/STTPrivacyGuard-Setup-1.4.3.exe').is_file(),
                    'rule_count': len(rules), 'active_rules': sum(bool(r['enabled']) for r in rules), 'sample': SAMPLE,
                    'styles': STYLES, 'scenarios': SCENARIOS, 'steps': STEPS, 'narration': NARRATION, 'limits': LIMITS,
                    'purpose': PURPOSE, 'overview': OVERVIEW, 'guide': GUIDE, 'guides':{'batch':BATCH_GUIDE,'limits':LIMITS_GUIDE.replace('설치 폴더의 data에는 관리자 기준·설정·즐겨찾기·이력이 있습니다. 업데이트 시 보존합니다.', 'Service/STTPrivacyGuard/db에 기준·설정·이력을 보관하며 검사 결과는 브라우저별로 구분합니다.').replace('관리자 인증은 기준 변경과 업데이트 설정에 적용합니다.', '관리자 인증은 기준 변경에 적용합니다.'),'screen':SCREEN_GUIDE,'start':START_GUIDE}}
        if action == 'preferences':
            path = self.owner_root(owner) / 'document-settings.protected.json'
            return {'settings': {**(protected_read(path) if path.exists() else Store._document_settings({})), 'extensions': sorted(SUPPORTED)}}
        if action == 'rules':
            return {'rules': self.store.snapshot(), 'sources': SOURCES}
        if action == 'jobs':
            return {'jobs': self.list_jobs(owner)}
        if action == 'job':
            return self.public_job(self.job(owner, value('id')))
        if action == 'result':
            result = self.result(owner, value('id'))
            if not result:
                return {'result': None}
            if 'results' in result:
                offset = max(0, int(value('offset', '0')))
                return {'result': {**result, 'results': result['results'][offset:offset+50], 'total': len(result['results']), 'offset': offset}}
            artifacts = self.job_root(owner, value('id')) / 'artifacts'
            paths = self.masked_result_paths(result, artifacts) if self.job(owner, value('id'))['kind'] in ('folder','import') else [p for p in artifacts.rglob('*') if p.is_file() and not p.is_symlink()]
            result['files'] = [{'name': p.relative_to(artifacts).as_posix(), 'size': p.stat().st_size} for p in paths]
            return {'result': result}
        if action == 'detail':
            result = self.result(owner, value('id'))
            index = int(value('index', '1')) - 1
            if not result or not 0 <= index < len(result.get('results', [])):
                raise PrivacyError('상세 결과를 찾을 수 없습니다.', 404)
            return {'result': result['results'][index]}
        if action == 'history':
            offset = max(0, int(value('offset', '0')))
            menu=value('menu')
            if menu in ('single','batch','folder'):
                kinds={'single':{'single'},'batch':{'batch'},'folder':{'folder','import'}}[menu]
                names={'single':'직접 검사','batch':'템플릿 파일 검사','folder':'파일 검사','import':'이전 결과 열기'}
                records=[{'id':j['id'],'at':j['started_at'],'action':names[j['kind']],
                          'count':j.get('result_count',j.get('total') or (1 if j['kind']=='single' else None)),'status':j['status']}
                         for j in self.list_jobs(owner) if j['kind'] in kinds]
            elif menu=='master':
                records=[{**r,'count':1,'status':('ON' if r['enabled'] else 'OFF') if 'enabled' in r else r.get('status','저장 완료')}
                         for r in reversed(self.store.history()) if r['action'] in ('관리자 기준 저장','관리자 기준 삭제','검사 기준 ON/OFF')]
            elif menu:raise PrivacyError('이력 메뉴를 확인하세요.')
            else:records=list(reversed(self.store.history()))
            search = value('q')
            if search:
                records = [r for r in records if search.casefold() in json.dumps(r, ensure_ascii=False).casefold()]
            return {'records': records[offset:offset+50], 'total': len(records), 'offset': offset}
        raise PrivacyError('Not found', 404)

    def post(self, action, body, owner, local):
        if not isinstance(body, dict):
            raise PrivacyError('요청 형식을 확인하세요.')
        if not local:raise PrivacyError('직원은 배포용 프로그램을 내려받아 본인 PC에서 검사하세요.',403)
        if action.startswith('uploads/') or body.get('upload_id'):raise PrivacyError('파일 업로드 기능은 사용하지 않습니다.',403)
        token = body.get('admin_token', '')
        if action == 'admin/create':
            if not local:
                raise PrivacyError('최초 관리자 설정은 서버 PC에서 진행해 주세요.', 403)
            return {'token': self.store.create_admin(body.get('password', ''))}
        if action == 'admin/login':
            return {'token': self.store.login(body.get('password', ''))}
        if action == 'admin/logout':
            self.store.logout(token)
            return {'ok': True}
        if action == 'rules/check':
            candidate = deepcopy(body.get('rule', {}))
            validate_rule(candidate)
            return {'issues': duplicate_checks(candidate, self.store.snapshot(), candidate.get('id')),
                    'matches': len(matches_for(candidate.get('example', ''), candidate)) if candidate.get('example') else 0}
        if action == 'rules/check-all':
            rules = self.store.snapshot()
            return {'issues': [{'rule': r['name'], **issue} for r in rules for issue in duplicate_checks(r, rules, r['id'])]}
        if action == 'rules/save':
            ident = self.store.save_rule(token, body.get('rule', {}), body.get('reason', ''), body.get('acknowledge_overlap') is True)
            return {'id': ident}
        if action == 'rules/toggle':
            self.store.toggle_rule(token, body.get('id'), body.get('reason', ''))
            return {'ok': True}
        if action == 'rules/delete':
            self.store.delete_rule(token, body.get('id'), body.get('reason', ''))
            return {'ok': True}
        if action == 'preferences':
            value = body.get('settings', {})
            if not isinstance(value, dict):raise PrivacyError('검사 옵션 형식을 확인하세요.')
            settings = Store._document_settings({**value, 'extensions': sorted(SUPPORTED)})
            protected_write(self.owner_root(owner) / 'document-settings.protected.json', settings)
            return {'settings': settings}
        if action == 'uploads/discard':
            ident = body.get('id', '')
            self.upload_folder(owner, ident)
            self.cleanup_upload(owner, ident)
            return {'ok': True}
        if action == 'acknowledge':
            self.store.acknowledge(VERSION)
            return {'ok': True}
        if action == 'uploads/start':
            return self.start_upload(owner, body.get('kind', 'folder'))
        if action in ('single', 'batch', 'folder', 'import'):
            return self.inspect(owner, body, action, local)
        if action == 'cancel':
            job = self.job(owner, body.get('id'))
            job['cancel'].set()
            if job['status'] == 'waiting':
                job.update(status='cancelled', phase='시연 취소')
                self.save(owner, job)
            return {'ok': True}
        if action == 'simulation/create':
            job = self.create(owner, 'simulation')
            try:
                self.simulations[job['id']] = Simulation(self.job_root(owner, job['id']) / 'artifacts', body.get('scenario', 'single'), {'custom': body.get('custom', 'ON')})
            except Exception:
                job.update(status='failed')
                self.save(owner, job)
                raise
            job.update(status='waiting', total=4, phase='시연 준비 완료')
            self.save(owner, job)
            return self.public_job(job)
        if action == 'simulation/step':
            job = self.job(owner, body.get('id'))
            with self.lock:
                simulation = self.simulations.get(job['id'])
                if job['kind'] != 'simulation' or job['status'] != 'waiting' or simulation is None:
                    raise PrivacyError('진행 가능한 시연 단계가 없습니다.', 409)
                if any(j['owner'] == owner and j['status'] == 'running' for j in self.jobs.values()):
                    raise PrivacyError('현재 작업이 완료된 후 진행하세요.', 409)
                job.update(status='running', phase=STEPS[simulation.stage])
            def step():
                try:
                    simulation.perform(simulation.stage, job['cancel'])
                    protected_write(self.job_root(owner, job['id']) / 'result.protected.json', {'frames': simulation.frames, 'scenario': simulation.scenario, 'stage': simulation.stage, 'checked': getattr(simulation, 'checked', None)})
                    job.update(status='complete' if simulation.stage == 4 else 'waiting', progress=simulation.stage, phase='시연 완료' if simulation.stage == 4 else '다음 단계 대기')
                except Exception as error:
                    job.update(status='cancelled' if isinstance(error, InterruptedError) else 'failed', error=str(error)[:500])
                self.save(owner, job)
            threading.Thread(target=step, daemon=True, name='stt-simulation').start()
            return self.public_job(job)
        raise PrivacyError('Not found', 404)

    @staticmethod
    def masked_result_paths(result, artifacts):
        if not isinstance(result, dict):return []
        paths=[]
        for record in (result.get('report') or {}).get('results', []):
            name=record.get('output')
            if not isinstance(name,str) or not name or Path(name).name!=name or Path(name).suffix.lower() not in SUPPORTED:continue
            path=artifacts / result.get('folder','') / name
            if path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(artifacts.resolve()):paths.append(path)
        return list(dict.fromkeys(paths))

    def download(self, query, owner):
        if query.get('kind',[''])[0]=='installer':
            path=Path(__file__).resolve().parents[1]/'distribution/STTPrivacyGuard-Setup-1.4.3.exe'
            if not path.is_file():raise PrivacyError('설치 파일을 찾을 수 없습니다.',404)
            return path,'application/octet-stream',path.name
        value = lambda name, default='': query.get(name, [default])[0]
        kind = value('kind')
        if kind == 'template':
            temp = self.owner_root(owner) / 'template.csv'
            save_template(temp)
            return temp, 'text/csv; charset=utf-8', '상담STT_템플릿.csv'
        ident = value('id')
        job = self.job(owner, ident)
        if job['kind'] == 'single':
            raise PrivacyError('직접 검사 결과는 화면에서 확인하거나 복사해 주세요. 파일 저장은 제공하지 않습니다.', 403)
        folder = self.job_root(owner, ident) / 'artifacts'
        if job['status'] in ('running', 'waiting'):
            raise PrivacyError('작업이 완료된 뒤 내려받으세요.', 409)
        result = self.result(owner, ident)
        if kind == 'export':
            ext = value('format')
            if ext not in ('csv', 'txt', 'json') or not result or 'results' not in result:
                raise PrivacyError('내보낼 결과와 파일 형식을 확인하세요.')
            if result.get('rules_version') != fingerprint(self.store.snapshot()):
                raise PrivacyError('검사 기준이 변경되었습니다. 다시 검사한 후 저장하세요.', 409)
            path = folder / ('STT_개인정보처리결과.' + ext)
            export_results(path, result['results'], result.get('notes', []))
            self.store.audit('처리 결과 저장', count=len(result['results']), status='원문 제외')
            return path, mimetypes.guess_type(path.name)[0] or 'application/octet-stream', path.name
        output_only = job['kind'] in ('folder', 'import')
        masked_paths = self.masked_result_paths(result, folder) if output_only else []
        if kind == 'zip':
            if output_only and not masked_paths:raise PrivacyError('다운로드할 마스킹 결과 파일이 없습니다.',404)
            path = folder.parent / ('STT_마스킹결과.zip' if output_only else 'STT_검사결과.zip')
            # Immutable completed job outputs; write the archive on disk, not in RAM.
            with self.archive_lock:
                if not path.exists():
                    temp = path.with_suffix('.zip.tmp')
                    try:
                        with zipfile.ZipFile(temp, 'w', compression=zipfile.ZIP_DEFLATED) as archive:
                            for file in (masked_paths if output_only else folder.rglob('*')):
                                if file.is_file() and not file.is_symlink():
                                    archive.write(file, file.relative_to(folder).as_posix())
                        os.replace(temp, path)
                    finally:
                        temp.unlink(missing_ok=True)
            return path, 'application/zip', ('STT_마스킹결과_' if output_only else 'STT_검사결과_') + ident[:8] + '.zip'
        name = value('file')
        path = (folder / name).resolve()
        if output_only and path not in {p.resolve() for p in masked_paths}:raise PrivacyError('마스킹 결과 파일만 다운로드할 수 있습니다.',404)
        if not name or not path.is_relative_to(folder.resolve()) or not path.is_file() or path.is_symlink():
            raise PrivacyError('파일을 찾을 수 없습니다.', 404)
        if path.suffix.lower() not in ('.csv', '.txt', '.json', '.docx', '.xlsx'):
            raise PrivacyError('지원하지 않는 결과 파일입니다.', 404)
        return path, mimetypes.guess_type(path.name)[0] or 'application/octet-stream', path.name

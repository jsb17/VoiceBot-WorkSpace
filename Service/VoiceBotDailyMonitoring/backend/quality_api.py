from concurrent.futures import ThreadPoolExecutor,wait,FIRST_COMPLETED,CancelledError
from datetime import date,timedelta
import hashlib
import json
import mimetypes
import os
from pathlib import Path
import re
import secrets
import shutil
import tempfile
import threading
import time
from quality.execution import Execution
from quality.store import Repository,atomic_json,now,shared_connection
from quality.collector import BrowserCollector,conversation_url
from quality.documents import Criteria,read_calls,check_xlsx
from quality.reviewer import Reviewer,ENGINE_VERSION
from quality.api_errors import diagnostics,public_message,is_rate_limit
from quality.workbook import write_review,stats_for
from quality.aicc import join_workbook,read_aicc,aicc_url
from quality.insights import build_insights
from quality.timing import summarize,intervals,export_with_timing
from quality.report_view import overview,detail
from quality.criteria_refresh import refresh as refresh_criteria_files


class QualityError(ValueError):
    def __init__(self,message,status=400):super().__init__(message);self.status=status


def version_value(value):
    if not isinstance(value,str) or not re.fullmatch(r'[A-Za-z0-9_.-]{1,40}',value):raise QualityError('보이스봇 버전은 v5처럼 입력하세요.')
    return value


class QualityService:
    def __init__(self,root=None,collector=None,reviewer_factory=Reviewer,clock=now):
        self.repo=Repository(root);self.collector=collector or BrowserCollector(self.repo);self.reviewer_factory=reviewer_factory;self.clock=clock
        self.lock=threading.RLock();self.log_lock=threading.Lock();self.stop=threading.Event();self.active=None;self.cancel=threading.Event();self.operation={'status':'idle'};self.insight_cache={};self.report_cache={};self.criteria_refreshing=False;self.export_lock=threading.Lock();self.stats_cache={};self.api_wait=None;self.execution=None;self.restarting=False;self.preview=None;self.preview_temp=None;self.last_run_id=None;self.sample_size=0;self.owns_collector=True;self.analysis_cache={};self.trend_cache={}
        settings=self.repo.settings()
        if settings.get('automatic_flow_revision')!='daily-2350-v1':
            settings.update(browser_channel='chrome',schedule_time='23:50',automatic_flow_revision='daily-2350-v1')
            atomic_json(self.repo.root/'settings.json',settings)
        if 'criteria_start_date' not in settings:
            settings['criteria_start_date']=(self.clock().date()+timedelta(days=1)).isoformat();atomic_json(self.repo.root/'settings.json',settings)
        from quality.plain_reasons import PROMPT_MARKER,PLAIN_INSTRUCTIONS
        prompt_path=self.repo.root/'eval/prompt/review.md'
        if prompt_path.is_file():
            content=prompt_path.read_text(encoding='utf-8')
            if PROMPT_MARKER not in content:
                from quality.criteria_refresh import atomic_write
                archive=prompt_path.parent/'archive'/('before_plain_reasons_'+self.clock().strftime('%Y%m%d_%H%M%S')+'_'+secrets.token_hex(3)+'.md')
                try:
                    atomic_write(archive,content.encode('utf-8'))
                    atomic_write(prompt_path,(content.rstrip()+'\n\n'+PLAIN_INSTRUCTIONS).encode('utf-8'))
                except OSError as error:
                    # The mandatory system instruction still applies if Windows temporarily locks the file.
                    self.repo.log('prompt_guidance_migration_deferred',error_type=type(error).__name__)


    def preview_running(self):
        return bool(self.preview and (self.preview.active or self.preview.criteria_refreshing or self.preview.operation.get('status')=='running'))

    def clear_preview(self):
        with self.lock:
            if self.preview_running():raise QualityError('테스트가 끝난 뒤 임시 결과를 닫아 주세요.',409)
            if self.preview:self.preview.close()
            if self.preview_temp:self.preview_temp.cleanup()
            self.preview=None;self.preview_temp=None

    def start_preview(self):
        with self.lock:
            if self.active or self.criteria_refreshing or self.operation.get('status')=='running' or self.restarting or self.preview_running():raise QualityError('진행 중인 작업이 끝난 뒤 테스트하세요.',409)
            self.clear_preview()
            self.preview_temp=tempfile.TemporaryDirectory(prefix='voicebot-quality-test-')
            root=Path(self.preview_temp.name)
            for folder in ('eval/base_doc','eval/prompt'):
                shutil.copytree(self.repo.root/folder,root/folder,dirs_exist_ok=True)
            # Borrow authentication/browser only. Test runs/cache/artifacts use a disposable DB.
            parent=self
            class BorrowedCollector:
                def __getattr__(self,name):return getattr(parent.collector,name)
                def __setattr__(self,name,value):setattr(parent.collector,name,value)
                def close(self):pass
            child=QualityService(root,BorrowedCollector(),self.reviewer_factory,self.clock)
            child.owns_collector=False;child.sample_size=5;self.preview=child
            try:
                run=child.new_run('2026-12-23','v9');child.active=run['id'];child.last_run_id=run['id'];child.new_execution(run['day'])
                child.repo.update(run['id'],analysis_kind='manual',end_day=run['day'])
                def prepare():
                    try:
                        child.checkpoint('criteria','보이스봇 사이트 · 최신 기준 문서를 확인합니다.')
                        self.refresh_criteria(cancel=child.cancel)
                        for folder in ('eval/base_doc','eval/prompt'):shutil.copytree(self.repo.root/folder,root/folder,dirs_exist_ok=True)
                        manifest=self.repo.root/'criteria-refresh.json'
                        if manifest.exists():shutil.copy2(manifest,root/'criteria-refresh.json')
                        child.process(run['id'],'pipeline',False)
                    except Exception as error:
                        child.repo.update(run['id'],status='cancelled' if isinstance(error,InterruptedError) else 'failed',error=str(error)[:400])
                        child.active=None
                        if child.execution:child.execution.finish()
                threading.Thread(target=prepare,daemon=True,name='quality-preview-prepare').start()
                return child.repo.run(run['id'])
            except BaseException:
                child.active=None;self.clear_preview();raise

    def start_selected(self,day,version):
        day=date.fromisoformat(day).isoformat();version=version_value(version)
        current=self.clock()
        if day>current.date().isoformat():raise QualityError('미래 날짜의 상담 이력은 검수할 수 없습니다.')
        with self.lock:
            if self.preview_running() or self.active or self.criteria_refreshing or self.operation.get('status')=='running' or self.restarting:raise QualityError('다른 분석이 진행 중입니다.',409)
            if self.preview:self.clear_preview()
            self.new_execution(day)
            self.operation={'status':'running','kind':'daily_retry','target_day':day,'error':''}
        cutoff=current.isoformat() if day==current.date().isoformat() else ''
        def prepare():
            try:
                self.checkpoint('version',f'보이스봇 사이트 · {day} / {version} 상담 수집을 준비합니다.')
                self.collector.call('ensure_login',cancel=self.cancel)
                self.checkpoint('criteria','최신 유즈케이스·의도/세부의도 기준 문서를 갱신합니다.')
                self.refresh_criteria();self.checkpoint()
                self.begin(day,version,analysis_kind='daily',analysis_day=current.date().isoformat(),cutoff_at=cutoff)
                self.operation={'status':'complete','kind':'daily_retry','error':''}
            except Exception as error:
                self.operation={'status':'failed','kind':'daily_retry','target_day':day,'error':str(error)[:400]}
                if self.execution:self.execution.finish()
        threading.Thread(target=prepare,daemon=True,name='quality-selected-day').start()
        return self.operation

    def checkpoint(self,stage=None,detail=None):
        control=self.execution
        if control and not control.finished:
            control.update(stage,detail)
            control.checkpoint()

    def new_execution(self,day):
        self.cancel=threading.Event()
        self.execution=Execution(day,self.cancel)
        self.collector.execution=self.execution
        self.collector.progress_callback=self.collection_progress

    def collection_progress(self,event,**data):
        control=self.execution
        if not control or control.finished:return
        if event in ('aicc_page_started','aicc_page_collected'):
            page=data.get('page');total=data.get('total_pages') or control.total_pages
            text=('총 '+str(total)+'페이지 중 ' if total else '')+str(page)+'페이지 상담 이력 '+('수집 중' if event.endswith('started') else '저장 완료')
            control.update('uplus','U+ 사이트 · '+text,page=page,total_pages=total)

    def restart_daily(self):
        cutoff_at=self.clock().isoformat()
        with self.lock:
            if self.preview_running():raise QualityError('관리자 임시 테스트가 진행 중입니다.',409)
            if self.restarting:raise QualityError('새로 시작할 준비 중입니다.',409)
            if self.active and self.repo.run(self.active).get('analysis_kind')!='daily':raise QualityError('수동 분석 완료 후 일일 분석을 새로 시작하세요.',409)
            if self.operation.get('status')=='running' and self.operation.get('kind')!='daily_retry':raise QualityError('현재 연결 작업 완료 후 다시 시도하세요.',409)
            if self.preview:self.clear_preview()
            self.restarting=True;self.cancel.set()
            if self.execution:self.execution.resume()
        def restart():
            try:
                deadline=time.monotonic()+960
                while self.active or self.criteria_refreshing or self.operation.get('status')=='running':
                    if self.stop.wait(.2):return
                    if time.monotonic()>deadline:raise QualityError('현재 요청 정리가 지연됩니다. 완료 후 새로 시작하세요.')
                with self.lock:
                    self.restarting=False
                    self.operation_start('daily_retry',cutoff_at=cutoff_at)
            except Exception as error:self.operation={'status':'failed','kind':'daily_retry','error':str(error)[:400]}
            finally:self.restarting=False
        threading.Thread(target=restart,daemon=True,name='quality-restart').start()
        return {'ok':True,'restarting':True}

    def log(self,event,**data):
        with self.log_lock:
            if event=='api_rate_wait':
                self.api_wait={'run_id':data.get('run_id'),'retry_attempt':data.get('retry_attempt'),
                               'until':time.monotonic()+float(data.get('wait_seconds',0))}
            elif event=='api_request_ready':self.api_wait=None
            self.repo.log(event,**data)

    def wait_status(self):
        value=self.api_wait
        if not value or not self.active or value['run_id']!=self.active:return None
        remaining=max(0,value['until']-time.monotonic())
        return {'retry_attempt':value['retry_attempt'],'remaining_seconds':int(remaining)+1} if remaining else None

    def start_scheduler(self):threading.Thread(target=self.schedule,daemon=True,name='quality-midnight-scheduler').start()
    def close(self):
        self.stop.set();self.cancel.set()
        if self.preview:self.preview.close()
        if self.preview_temp and not self.preview_running():self.preview_temp.cleanup()
        if self.execution:self.execution.resume()
        if not self.owns_collector:return
        if hasattr(self.collector,'close'):self.collector.close()
        elif hasattr(self.collector,'stop'):self.collector.stop.set()

    def refresh_criteria(self,cancel=None):
        with self.lock:
            if self.active or self.criteria_refreshing:raise QualityError('검수 또는 기준 갱신이 진행 중입니다. 완료 후 다시 시도하세요.',409)
            self.criteria_refreshing=True
        day=self.clock().date().isoformat()
        try:
            self.repo.execute("INSERT INTO tasks(day,name,status,error) VALUES(?,'criteria','running','') ON CONFLICT(day,name) DO UPDATE SET status='running',error=''",(day,))
            result=refresh_criteria_files(self.repo,self.collector,cancel if cancel is not None else self.cancel if self.execution and not self.execution.finished else self.stop,clock=self.clock)
            self.repo.execute("INSERT INTO tasks(day,name,status,error) VALUES(?,'criteria','done','') ON CONFLICT(day,name) DO UPDATE SET status='done',error=''",(day,))
            self.log('criteria_refreshed',day=day,usecases=result['usecase_count'],intents=result['intent_count'],files=result['files'],backup=result['backup'])
            return result
        except Exception as error:
            self.repo.execute("INSERT INTO tasks(day,name,status,error) VALUES(?,'criteria','failed',?) ON CONFLICT(day,name) DO UPDATE SET status='failed',error=excluded.error",(day,str(error)[:400]))
            self.log('criteria_refresh_failed',day=day,error_type=type(error).__name__)
            raise
        finally:
            with self.lock:self.criteria_refreshing=False

    def refresh_version(self,day=None,ensure_login=False):
        day=day or self.clock().date().isoformat();value=self.collector.call('ensure_login' if ensure_login else 'version',cancel=self.cancel)
        self.repo.execute('''INSERT INTO versions VALUES(?,?,?,NULL) ON CONFLICT(day) DO UPDATE SET
            version=excluded.version,checked_at=excluded.checked_at,error=NULL''',
            (day,version_value(value['version']),value['checked_at']))
        self.log('version_confirmed',day=day,version=value['version'])
        return value

    def operation_start(self,kind,cutoff_at=''):
        with self.lock:
            if self.preview_running():raise QualityError('관리자 임시 테스트가 진행 중입니다.',409)
            if self.restarting:raise QualityError('새로 시작할 준비 중입니다.',409)
            if self.criteria_refreshing:raise QualityError('검수 기준 갱신이 진행 중입니다.',409)
            if self.operation['status']=='running':raise QualityError('연결 확인 작업이 진행 중입니다.',409)
            if kind in ('criteria','daily_retry') and self.active:raise QualityError('검수 작업이 끝난 뒤 기준을 갱신하세요.',409)
            self.operation={'status':'running','kind':kind,'error':''}
            if kind=='daily_retry':self.new_execution(self.clock().date().isoformat())
        def run():
            try:
                value=self.retry_daily(cutoff_at) if kind=='daily_retry' else self.refresh_criteria() if kind=='criteria' else self.collector.call(kind) if kind in ('login','aicc_login') else self.refresh_version()
                if kind=='login':
                    day=self.clock().date().isoformat()
                    self.repo.execute('INSERT INTO versions VALUES(?,?,?,NULL) ON CONFLICT(day) DO UPDATE SET version=COALESCE(versions.version,excluded.version),error=NULL',
                                      (day,version_value(value['version']),value['checked_at']))
                self.operation={'status':'complete','kind':kind,'version':value.get('version'),'error':''}
            except Exception as error:
                self.operation={'status':'failed','kind':kind,'error':str(error)[:400]}
                if kind=='daily_retry' and self.execution:self.execution.finish()
        threading.Thread(target=run,daemon=True,name='quality-connect').start()
        return self.operation

    def new_run(self,day,version,status='queued',input_path=None):
        day=date.fromisoformat(day).isoformat();version=version_value(version)
        ident=secrets.token_hex(12);stamp=self.clock().isoformat()
        self.repo.execute('INSERT INTO runs(id,day,version,status,created_at,updated_at,input_path) VALUES(?,?,?,?,?,?,?)',
                          (ident,day,version,status,stamp,stamp,input_path))
        self.repo.update(ident,analysis_kind='manual')
        return self.repo.run(ident)

    def import_file(self,day,version,length,stream):
        day=date.fromisoformat(day).isoformat();version=version_value(version)
        if not 0<length<=100*1024**2:raise QualityError('상담 XLSX는 최대 100MB까지 업로드할 수 있습니다.',413)
        path=self.repo.root/'input'/day/version/('콜기록_'+day.replace('-','')+'_'+secrets.token_hex(5)+'.xlsx');path.parent.mkdir(parents=True,exist_ok=True)
        try:
            with path.open('xb') as target:
                remaining=length
                while remaining:
                    chunk=stream.read(min(1024*1024,remaining))
                    if not chunk:raise QualityError('파일 업로드가 중단됐습니다.')
                    target.write(chunk);remaining-=len(chunk)
            parsed=read_calls(path,day,version)
        except BaseException:path.unlink(missing_ok=True);raise
        run=self.new_run(day,version,'downloaded',self.repo.relative(path));self.repo.update(run['id'],total=len(parsed['calls']),input_hash=hashlib.sha256(path.read_bytes()).hexdigest())
        self.log('xlsx_imported',run_id=run['id'],total=len(parsed['calls']))
        return self.repo.run(run['id'])

    def begin(self,day,version,mode='pipeline',source_run=None,force=False,review_limit=0,local_paths=None,analysis_kind='manual',analysis_day='',ag_only=False,end_day='',cutoff_at=''):
        day=date.fromisoformat(day).isoformat();version=version_value(version)
        end_day=date.fromisoformat(end_day or day).isoformat()
        if end_day<day:raise QualityError('종료일은 시작일 이후로 지정하세요.')
        if not ag_only:aicc_url(day,end_day)
        if type(review_limit) is not int or review_limit not in (0,10):raise QualityError('테스트 검수는 최대 10건만 지정할 수 있습니다.')
        if review_limit and mode not in ('pipeline','review'):raise QualityError('테스트는 검수 실행에만 적용할 수 있습니다.')
        if mode not in ('pipeline','collect','review','join'):raise QualityError('실행 방식을 확인하세요.')
        with self.lock:
            if self.criteria_refreshing or self.operation.get('kind')=='criteria' and self.operation['status']=='running':raise QualityError('검수 기준을 갱신 중입니다. 완료 후 검수하세요.',409)
            if self.preview_running():raise QualityError('관리자 임시 테스트가 진행 중입니다.',409)
            if self.restarting:raise QualityError('새로 시작할 준비 중입니다.',409)
            if self.active:raise QualityError('다른 수집·검수 작업이 진행 중입니다.',409)
            if self.operation.get('status')=='running' and self.operation.get('kind')=='daily_retry' and analysis_kind!='daily':raise QualityError('일일 분석 준비 중입니다.',409)
            input_path=None
            if source_run:
                original=self.repo.run(source_run)
                if not original['input_path']:raise QualityError('재검수할 원본 파일이 없습니다.')
                if original['day']!=day or original['version']!=version:raise QualityError('원본의 날짜·버전이 요청과 다릅니다.')
                input_path=original['input_path']
            if not ag_only and not local_paths and mode!='collect' and (not source_run or not original.get('aicc_path')) and hasattr(self.collector,'validate_aicc_day'):self.collector.validate_aicc_day(day)
            if mode=='review' and not input_path and not local_paths:raise QualityError('검수할 원본 실행을 선택하세요.')
            run=self.new_run(day,version,input_path=input_path);self.active=run['id']
            if analysis_kind!='daily' or not self.execution or self.execution.finished:self.new_execution(day)
            self.last_run_id=run['id']
            self.repo.update(run['id'],review_limit=review_limit,analysis_kind=analysis_kind,analysis_day=analysis_day,ag_only=int(ag_only),end_day=end_day,cutoff_at=cutoff_at)
            if source_run and original.get('aicc_path') and mode!='join':self.repo.update(run['id'],aicc_path=original['aicc_path'])
        threading.Thread(target=self.process,args=(run['id'],mode,force,local_paths),daemon=True,name='quality-review-pipeline').start()
        return self.repo.run(run['id'])

    def join_input(self,ident,parsed=None):
        run=self.repo.run(ident)
        if not run['input_path']:raise QualityError('조인할 콜이력 XLSX가 없습니다.')
        csv_path=self.repo.file(run['aicc_path']) if run.get('aicc_path') else self.repo.root/'input'/run['day']/run['version']/('AICC_'+ident[:12]+'.csv')
        collection={}
        if not run.get('aicc_path'):
            self.checkpoint('uplus','U+ 사이트 · 상담이력 전체 페이지 수집 준비 중')
            options={'target_ids':[c['call_id'] for c in (parsed or read_calls(self.repo.file(run['input_path'])))['calls']]} if self.sample_size else {}
            collection=self.collector.call('aicc_download',day=run['day'],end_day=run.get('end_day') or run['day'],path=str(csv_path),cancel=self.cancel,**options)
            self.repo.update(ident,aicc_path=self.repo.relative(csv_path))
        if self.cancel.is_set():raise InterruptedError('조인을 취소했습니다.')
        self.checkpoint('join','대화 ID·화자·발화 순서로 조인하고 봇 응답 시간을 계산합니다.')
        self.repo.update(ident,status='joining')
        target=self.repo.root/'joined'/run['day']/run['version']/('콜기록_'+run['day'].replace('-','')+'_조인_'+ident[:12]+'.xlsx')
        report=join_workbook(self.repo.file(run['input_path']),csv_path,target,parsed=parsed)
        if isinstance(collection,dict):report.update({key:collection[key] for key in ('pages','conversations','rows') if key in collection})
        self.repo.update(ident,status='joined',joined_path=self.repo.relative(target),total=report['total_calls'],join_stats=json.dumps(report,ensure_ascii=False))
        self.log('aicc_joined',run_id=ident,total_utterances=report['total_utterances'],matched_utterances=report['matched_utterances'],unmatched_utterances=report['unmatched_utterances'])
        return target

    def import_aicc(self,source_run,length,stream):
        with self.lock:
            if self.active:raise QualityError('진행 중인 수집·검수 작업이 있습니다.',409)
            original=self.repo.run(source_run)
            if not original['input_path']:raise QualityError('콜이력 원본을 먼저 업로드하거나 수집하세요.')
            if not 0<length<=100*1024**2:raise QualityError('U+ 사이트 CSV는 최대 100MB까지 지원합니다.',413)
            run=self.new_run(original['day'],original['version'],input_path=original['input_path']);self.active=run['id'];self.cancel=threading.Event()
        path=self.repo.root/'input'/run['day']/run['version']/('AICC_'+run['id'][:12]+'.csv');path.parent.mkdir(parents=True,exist_ok=True)
        try:
            with path.open('xb') as out:
                remaining=length
                while remaining:
                    block=stream.read(min(remaining,1024*1024))
                    if not block:raise QualityError('U+ 사이트 CSV 업로드가 중단됐습니다.')
                    out.write(block);remaining-=len(block)
            read_aicc(path);self.repo.update(run['id'],aicc_path=self.repo.relative(path));self.join_input(run['id'])
            return self.repo.run(run['id'])
        except Exception as error:
            self.repo.update(run['id'],status='failed',error=str(error)[:500] if isinstance(error,ValueError) else 'U+ 사이트 CSV 조인 처리 실패');raise
        finally:
            with self.lock:self.active=None

    def process(self,ident,mode,force,local_paths=None):
        parsed=None;path=None;ordered={};criteria_hash=''
        try:
            run=self.repo.run(ident)
            self.log('run_started',run_id=ident,day=run['day'],version=run['version'],mode=mode)
            if local_paths:
                if self.cancel.is_set():raise InterruptedError('수동 분석을 중단했습니다.')
                folder=self.repo.root/'input'/run['day']/run['version'];folder.mkdir(parents=True,exist_ok=True)
                ag=folder/('콜상담_'+ident[:12]+'.xlsx');uplus=folder/('상담이력_'+ident[:12]+'.csv')
                shutil.copyfile(local_paths[0],ag)
                fields={'input_path':self.repo.relative(ag)}
                if len(local_paths)>1 and not run.get('ag_only'):
                    shutil.copyfile(local_paths[1],uplus);read_aicc(uplus);fields['aicc_path']=self.repo.relative(uplus)
                self.repo.update(ident,**fields);run=self.repo.run(ident)
            path=self.repo.file(run['input_path']) if run['input_path'] else None
            if path is None:
                self.checkpoint('calls','보이스봇 사이트 · 콜상담 XLSX를 내려받는 중입니다.')
                self.repo.update(ident,status='collecting')
                path=self.repo.root/'input'/run['day']/run['version']/('콜기록_'+run['day'].replace('-','')+'_'+ident[:8]+'.xlsx')
                self.collector.call('download',day=run['day'],version='' if run['version']=='all' else run['version'],end_day=run.get('end_day') or run['day'],path=str(path),cancel=self.cancel)
                self.repo.update(ident,input_path=self.repo.relative(path))
            if self.sample_size or run.get('cutoff_at'):
                from quality.sample_input import select_calls
                select_calls(path,run['day'],run['version'],self.sample_size,run.get('cutoff_at') or '')
            parsed=self.read_run_calls(path,run);input_hash=hashlib.sha256(path.read_bytes()).hexdigest()
            self.repo.update(ident,total=min(len(parsed['calls']),run.get('review_limit') or len(parsed['calls'])),source_total=len(parsed['calls']),input_hash=input_hash,status='downloaded')
            self.log('collection_verified',run_id=ident,total=len(parsed['calls']))
            if self.cancel.is_set():raise InterruptedError('사용자가 작업을 취소했습니다.')
            if mode=='collect':return
            if not run.get('ag_only'):path=self.join_input(ident,parsed)
            if mode=='join':return
            parsed=self.read_run_calls(path,run);input_hash=hashlib.sha256(path.read_bytes()).hexdigest()
            self.repo.update(ident,input_hash=input_hash)
            criteria=Criteria(self.repo.root);criteria_hash=criteria.digest
            prompt_path=self.repo.root/'eval/prompt/review.md'
            if not prompt_path.exists():raise QualityError('검수 프롬프트 파일이 없습니다.')
            prompt=prompt_path.read_text(encoding='utf-8');prompt_hash=hashlib.sha256(prompt.encode()).hexdigest()
            prompt_snapshot=criteria.snapshot/('prompt_'+prompt_hash[:16]+'.md')
            if not prompt_snapshot.exists():prompt_snapshot.write_text(prompt,encoding='utf-8')
            config,key=shared_connection()
            if config.get('provider')!='azure':raise QualityError('선택한 공용 연결이 회사 Azure OpenAI가 아닙니다. 리포트 API 설정을 확인하세요.')
            evaluator=self.reviewer_factory(config,key,criteria,prompt,lambda event,**data:self.log(event,run_id=ident,**data))
            evaluator.execution=self.execution
            self.checkpoint('review','기준 문서로 대화 품질 검수를 준비합니다.')
            connection_hash=hashlib.sha256(json.dumps({k:config.get(k) for k in ('provider','endpoint','deployment','api_version')},sort_keys=True).encode()).hexdigest()
            self.repo.update(ident,status='reviewing',criteria_hash=criteria.digest,prompt_hash=prompt_hash)
            limit=run.get('review_limit') or 0
            targets=parsed['calls'][:limit] if limit else parsed['calls']
            self.repo.update(ident,total=len(targets),source_total=len(parsed['calls']))
            def review_one(call):
                self.checkpoint()
                if self.cancel.is_set():raise InterruptedError('검수를 중단했습니다.')
                cache_key=hashlib.sha256('|'.join([ENGINE_VERSION,input_hash,criteria.digest,prompt_hash,connection_hash,call['call_id']]).encode()).hexdigest()
                cached=[] if force else self.repo.query('SELECT payload FROM cache WHERE cache_key=?',(cache_key,))
                if cached:return json.loads(cached[0]['payload'])
                result=evaluator.review(call,self.cancel)
                self.repo.execute('INSERT OR REPLACE INTO cache VALUES(?,?)',(cache_key,json.dumps(result,ensure_ascii=False)))
                return result
            fatal=None;iterator=iter(targets);workers=self.repo.settings().get('workers',2)
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures={}
                def submit_one():
                    self.checkpoint()
                    if self.cancel.is_set():return
                    call=next(iterator,None)
                    if call is not None:futures[pool.submit(review_one,call)]=call
                for _ in range(workers):submit_one()
                while futures:
                    done,_=wait(futures,timeout=.25,return_when=FIRST_COMPLETED)
                    if self.cancel.is_set():
                        for future in futures:future.cancel()
                    for future in done:
                        call=futures.pop(future)
                        try:result=future.result()
                        except (InterruptedError,CancelledError):
                            self.cancel.set();continue
                        except Exception as error:
                            if type(error).__name__ in ('AuthenticationError','PermissionDeniedError','RateLimitError') or getattr(error,'status_code',None) in (401,403) or is_rate_limit(error):
                                self.log('call_api_failed',run_id=ident,sheet=call['sheet'],**diagnostics(error));fatal=public_message(error);self.cancel.set()
                                result={'call_id':call['call_id'],'status':'failed','label':'','reason':fatal}
                            else:
                                reason=str(error)[:800] if isinstance(error,ValueError) else 'API/통신 오류: '+type(error).__name__
                                result={'call_id':call['call_id'],'status':'failed','label':'','reason':reason}
                                self.log('call_failed',run_id=ident,sheet=call['sheet'],error_type=type(error).__name__)
                        self.repo.record(ident,call,result);ordered[call['call_id']]=result;self.repo.update(ident,progress=len(ordered))
                        if self.execution:self.execution.update('review',f'LLM 품질 검수 · {len(ordered)} / {len(targets)}건 판정 저장 완료')
                    if not self.cancel.is_set():
                        for _ in done:submit_one()
            stopped=self.cancel.is_set()
            if not stopped:self.checkpoint('save','검수 엑셀과 날짜·버전별 통계를 저장합니다.')
            self.save_checkpoint(ident,path,parsed,ordered,criteria_hash,'failed' if fatal else 'cancelled' if stopped else None,fatal or ('사용자가 중단했습니다. 완료된 판정까지 저장했습니다.' if stopped else ''))
        except InterruptedError as error:
            if parsed is not None and path is not None and mode not in ('collect','join'):
                try:self.save_checkpoint(ident,path,parsed,ordered,criteria_hash,'cancelled',str(error))
                except Exception as save_error:self.repo.update(ident,status='failed',error='중단 결과 저장 실패: '+type(save_error).__name__)
            else:self.repo.update(ident,status='cancelled',error=str(error)[:500])
        except Exception as error:
            message=str(error)[:600] if isinstance(error,ValueError) else '처리에 실패했습니다: '+type(error).__name__+'. 연결·파일 구조·API 설정을 확인하세요.'
            if parsed is not None and path is not None and ordered:
                try:self.save_checkpoint(ident,path,parsed,ordered,criteria_hash,'failed',message)
                except Exception as save_error:self.repo.update(ident,status='failed',error=message+' 중간 파일 저장 실패: '+type(save_error).__name__)
            else:self.repo.update(ident,status='failed',error=message)
            self.log('run_failed',run_id=ident,error_type=type(error).__name__)
        finally:
            try:
                final=self.repo.run(ident)
                if final.get('analysis_kind')=='daily':
                    task_status='done' if final['status']=='complete' else 'failed'
                    reason=final.get('error') or ('일부 대화 검수에 실패했습니다.' if final['status']=='partial' else '')
                    self.repo.execute("UPDATE tasks SET status=?,error=? WHERE day=? AND name='pipeline'",(task_status,reason[:400],final.get('analysis_day')))
            finally:
                with self.lock:
                    self.active=None
                    if self.execution:self.execution.finish()

    def read_run_calls(self,path,run):
        if not run.get('ag_only') and run['version']!='all' and (not run.get('end_day') or run['end_day']==run['day']):return read_calls(path,run['day'],run['version'])
        parsed=read_calls(path)
        for call in parsed['calls']:
            stamp=call.get('metadata',{}).get('시각','')
            if stamp and not run['day']<=stamp[:10]<=(run.get('end_day') or run['day']):raise QualityError('콜상담 데이터에 지정한 기간 밖의 대화가 있습니다.')
            version=call.get('metadata',{}).get('에이전트 버전','')
            if run['version']!='all' and version and version!=run['version']:raise QualityError('콜상담 데이터의 버전이 지정한 버전과 다릅니다.')
        return parsed

    def save_checkpoint(self,ident,path,parsed,ordered,criteria_hash,status=None,error=''):
        run=self.repo.run(ident);limit=run.get('review_limit') or 0
        results=[]
        for index,call in enumerate(parsed['calls']):
            value=ordered.get(call['call_id'])
            if value is None:
                excluded=bool(limit and index>=limit)
                value={'call_id':call['call_id'],'status':'excluded' if excluded else 'pending','label':'','reason':'테스트 대상 제외' if excluded else '중단으로 미검수'}
                self.repo.record(ident,call,value)
            results.append(value)
        self.repo.update(ident,status='writing')
        suffix='테스트10건' if limit else '중간검수' if status else '검수'
        output=self.repo.root/'output'/run['day']/run['version']/('콜기록_'+run['day'].replace('-','')+'_'+run['version']+'_'+suffix+'_'+ident[:8]+'.xlsx')
        stats=write_review(path,output,parsed,results,criteria_hash,include_timing=not run.get('ag_only'))
        final=status or ('test_complete' if limit else 'partial' if stats['failed'] else 'complete')
        self.repo.update(ident,status=final,output_path=self.repo.relative(output),stats=json.dumps(stats,ensure_ascii=False),error=error)
        self.log('workbook_saved',run_id=ident,total=stats['total'],good=stats['good'],bad=stats['bad'],failed=stats['failed'],pending=stats['pending'],excluded=stats['excluded'],status=final)

    def reserve(self,day,name):
        with self.repo.connect() as db:
            cursor=db.execute('INSERT OR IGNORE INTO tasks VALUES(?,?,?,?)',(day,name,'running',''))
            return cursor.rowcount==1

    def daily_query_version(self,conversation_day,current_version):
        rows=self.repo.query('SELECT version FROM versions WHERE day=? AND version IS NOT NULL',(conversation_day,))
        version=version_value(rows[0]['version'] if rows else current_version)
        self.log('daily_query_version',conversation_day=conversation_day,version=version,
            source='conversation_day_snapshot' if rows else 'current_version_fallback')
        return version

    def tick(self):
        current=self.clock();today=current.date().isoformat();settings=self.repo.settings()
        with self.lock:
            if self.preview_running() or self.restarting or self.active or self.criteria_refreshing or self.operation['status']=='running':return
            if not settings.get('schedule_enabled') or today<settings['schedule_start_date'] or current.strftime('%H:%M')<settings.get('schedule_time','23:50'):return
            # A separate durable reservation avoids old midnight tasks suppressing the new schedule.
            if not self.reserve(today,'daily-2350'):return
            self.operation={'status':'running','kind':'daily_retry','error':''}
            self.new_execution(today)
        try:
            self.retry_daily()
            self.repo.execute("UPDATE tasks SET status='started',error='' WHERE day=? AND name='daily-2350'",(today,))
            self.operation={'status':'complete','kind':'daily_retry','error':''}
        except Exception as error:
            self.repo.execute("UPDATE tasks SET status='failed',error=? WHERE day=? AND name='daily-2350'",(str(error)[:400],today))
            self.operation={'status':'failed','kind':'daily_retry','error':str(error)[:400]}
            if self.execution:self.execution.finish()

    def schedule(self):
        while not self.stop.wait(15):
            try:self.tick()
            except Exception as error:self.log('scheduler_failed',error_type=type(error).__name__)

    def timed_output(self,run):
        source=self.repo.file(run['output_path'])
        if run.get('ag_only'):return source
        _,parsed,_=self.report_source(run)
        original=self.repo.file(run.get('joined_path') or run['input_path'])
        stamp=hashlib.sha256((str(source)+str(source.stat().st_mtime_ns)+str(original.stat().st_mtime_ns)+'inline-review-export-3-no-json').encode()).hexdigest()[:16]
        target=self.repo.root/'output'/'timing-exports'/(source.stem+'_'+stamp+'.xlsx')
        with self.export_lock:
            if target.exists():return target
            rows=self.repo.query('SELECT call_id,payload FROM judgments WHERE run_id=?',(run['id'],))
            values={r['call_id']:json.loads(r['payload']) for r in rows}
            if {c['call_id'] for c in parsed['calls']}==set(values):
                write_review(original,target,parsed,[values[c['call_id']] for c in parsed['calls']],run.get('criteria_hash') or '')
                return target
            return export_with_timing(source,target,parsed)

    def report_source(self,run):
        path=self.repo.file(run.get('joined_path') or run['input_path'])
        stat=path.stat();limit=run.get('review_limit') or 0;key=(str(path),stat.st_mtime_ns,stat.st_size,limit)
        if key not in self.report_cache:
            parsed=read_calls(path)
            if len(self.report_cache)>=4:self.report_cache.pop(next(iter(self.report_cache)))
            self.report_cache[key]=(parsed,summarize(parsed['calls'][:limit] if limit else parsed['calls']))
        parsed,timing=self.report_cache[key]
        return path,parsed,timing

    def scoped_runs(self,rows,scope):
        if scope=='daily':return [r for r in rows if r.get('analysis_kind','legacy') in ('daily','legacy') and not r.get('review_limit')]
        if scope=='manual':return [r for r in rows if r.get('analysis_kind')!='daily']
        return rows

    def failures(self,ident):
        from collections import Counter
        rows=self.repo.query("SELECT call_id,payload FROM judgments WHERE run_id=? AND status='failed'",(ident,));items=[]
        for row in rows:
            reason=json.loads(row['payload']).get('reason','검수 실패')
            if 'quote' in reason or '인용문' in reason:category='기준 원문 인용 불일치'
            elif 'source_cell' in reason or '상태 셀' in reason:category='검수 대상 셀 불일치'
            elif '429' in reason:category='API 요청량 제한'
            elif '근거' in reason:category='판정 근거 검증 실패'
            elif 'API' in reason:category='API·통신 오류'
            else:category='출력 형식·판정 검증 실패'
            items.append({'call_id':row['call_id'],'category':category,'reason':reason[:320]})
        from quality.plain_reasons import failure_reason
        calls={}
        if items:
            try:
                saved=self.repo.run(ident)
                if saved.get('joined_path') or saved.get('input_path'):calls={c['call_id']:c for c in self.report_source(saved)[1]['calls']}
            except (ValueError,OSError):pass
        for item in items:item['reason']=failure_reason(item['reason'],calls.get(item['call_id']))
        counts=Counter(r['category'] for r in items)
        return {'total':len(items),'groups':[{'name':name,'count':n} for name,n in counts.most_common()],'items':items[:100]}

    def retry_daily(self,cutoff_at=''):
        day=self.clock().date().isoformat()
        self.repo.execute("INSERT INTO tasks VALUES(?,'prepare-2350','running','') ON CONFLICT(day,name) DO UPDATE SET status='running',error=''",(day,))
        try:
            result=self._retry_daily(cutoff_at)
            self.repo.execute("UPDATE tasks SET status='done',error='' WHERE day=? AND name='prepare-2350'",(day,))
            return result
        except Exception as error:
            self.repo.execute("UPDATE tasks SET status='failed',error=? WHERE day=? AND name='prepare-2350'",(str(error)[:400],day));raise

    def _retry_daily(self,cutoff_at=''):
        today=self.clock().date().isoformat();day=today
        self.checkpoint('version','보이스봇 사이트 · 자동 로그인 후 현재 Agent 버전을 확인합니다.')
        try:
            self.refresh_version(today,ensure_login=True)
            self.repo.execute("INSERT INTO tasks(day,name,status,error) VALUES(?,'version','done','') ON CONFLICT(day,name) DO UPDATE SET status='done',error=''",(today,))
        except Exception as error:
            self.repo.execute("INSERT INTO tasks(day,name,status,error) VALUES(?,'version','failed',?) ON CONFLICT(day,name) DO UPDATE SET status='failed',error=excluded.error",(today,str(error)[:400]));raise
        self.checkpoint('criteria','보이스봇 사이트 · 최신 유즈케이스와 의도/세부의도 기준 문서를 갱신합니다.')
        self.refresh_criteria()
        self.checkpoint()
        current_version=self.repo.query('SELECT version FROM versions WHERE day=?',(today,))[0]['version']
        version=current_version
        self.repo.execute("INSERT INTO tasks(day,name,status,error) VALUES(?,'pipeline','started','') ON CONFLICT(day,name) DO UPDATE SET status='started',error=''",(today,))
        try:return self.begin(day,version,analysis_kind='daily',analysis_day=today,**({'cutoff_at':cutoff_at} if cutoff_at else {}))
        except Exception as error:
            self.repo.execute("UPDATE tasks SET status='failed',error=? WHERE day=? AND name='pipeline'",(str(error)[:400],today));raise

    def daily_status(self):
        today=self.clock().date().isoformat();yesterday=today
        rows=self.repo.query("SELECT * FROM runs WHERE analysis_kind='daily' AND analysis_day=? AND day=? ORDER BY created_at DESC,rowid DESC LIMIT 1",(today,today));run=rows[0] if rows else None
        tasks={t['name']:t for t in self.repo.query('SELECT * FROM tasks WHERE day=?',(today,))}
        if not any(k in tasks for k in ('daily-2350','prepare-2350')):tasks={}
        legacy=False
        if run is None and not any(tasks.get(k,{}).get('status')=='failed' for k in ('prepare-2350','version','criteria','pipeline')):
            previous=self.repo.query("SELECT * FROM runs WHERE analysis_kind='legacy' AND day=? AND output_path IS NOT NULL AND COALESCE(review_limit,0)=0 ORDER BY created_at DESC,rowid DESC LIMIT 1",(yesterday,))
            if previous:run=previous[0];legacy=True
        schedule_time=self.repo.settings().get('schedule_time','23:50')
        state='waiting';reason=schedule_time+'에 오늘 버전·기준을 갱신하고 당일 상담 수집·조인·LLM 검수를 시작합니다.'
        if run:
            state=run['status'];reason=('이전 실행 결과 기준입니다. ' if legacy else '')+(run.get('error') or ('일부 대화의 판정 검증에 실패했습니다.' if state=='partial' else ''))
        elif any(tasks.get(k,{}).get('status')=='failed' for k in ('prepare-2350','version','criteria','pipeline')):
            state='failed';reason=next(tasks[k]['error'] for k in ('prepare-2350','criteria','version','pipeline') if tasks.get(k,{}).get('status')=='failed')
        elif not self.repo.settings().get('schedule_enabled'):state='disabled';reason='매일 자동 분석이 꺼져 있습니다.'
        elif self.clock().strftime('%H:%M')>=schedule_time:state='waiting';reason='오늘 자동 분석의 완료 결과가 아직 없습니다. 연결·예약 상태를 확인하세요.'
        if (self.operation.get('kind')=='daily_retry' and self.operation['status']=='running' and not self.active) or any(tasks.get(k,{}).get('status')=='running' for k in ('version','criteria')):
            state='preparing';reason='사이트 로그인 상태와 Agent 버전·검수 기준을 확인하고 있습니다. 저장된 계정으로 자동 로그인합니다. 추가 인증이 요구되면 연결 설정에서 확인해 주세요.'
        if self.operation.get('kind')=='daily_retry' and self.operation['status']=='failed':
            state='failed';reason=self.operation.get('error') or '사이트 로그인과 연결 상태를 확인하세요.'
        retry=run or next(iter(self.repo.query('SELECT * FROM runs WHERE day=? AND input_path IS NOT NULL ORDER BY created_at DESC,rowid DESC LIMIT 1',(yesterday,))),None)
        return {'analysis_day':today,'conversation_day':yesterday,'state':state,'reason':reason[:400],'run_id':run['id'] if run else None,'retry_source_id':retry['id'] if retry else None,'progress':run['progress'] if run else 0,'total':run['total'] if run else 0}

    def get(self,action,query,local):
        value=lambda name,default='':query.get(name,[default])[0]
        if value('preview')=='1':
            if not local:raise QualityError('임시 테스트 결과는 서버 PC 관리자만 조회할 수 있습니다.',403)
            if not self.preview:raise QualityError('임시 테스트 결과가 없습니다.',404)
            forwarded={k:v for k,v in query.items() if k not in ('preview','scope')}
            return self.preview.get(action,forwarded,local)

        if action=='status':
            today=self.clock().date().isoformat();versions=self.repo.query('SELECT * FROM versions WHERE day=?',(today,))
            settings=self.repo.settings();config,key=shared_connection()
            return {'today':today,'yesterday':(self.clock().date()-timedelta(days=1)).isoformat(),'server_time':self.clock().isoformat(),'aicc_connection':self.collector.aicc_status() if hasattr(self.collector,'aicc_status') else {'status':'unverified','message':'U+ 사이트 연결 미확인'},
                    'version':versions[0] if versions else None,'connection':self.collector.status(),'operation':self.operation,'settings':settings,
                    'can_manage':local,'can_analyze_dates':True,'manual_ag_only':True,'manual_range_joined':True,'live_dashboard':True,'key_saved':bool(key),'api_provider':config.get('provider'),'api_deployment':config.get('deployment'),
                    'criteria_refreshing':self.criteria_refreshing,'criteria_task':next(iter(self.repo.query("SELECT * FROM tasks WHERE day=? AND name='criteria'",(today,))),None),
                    'preview':{'available':bool(self.preview) and local,'running':self.preview_running(),'day':'2026-12-23','version':'v9','limit':5},
                    'recent_run':self.preview.repo.run(self.preview.last_run_id) if local and self.preview and (self.preview_running() or value('show_preview')=='1') and self.preview.last_run_id else self.repo.run(self.last_run_id) if self.last_run_id else None,
                    'execution':self.preview.execution.snapshot() if local and self.preview and (self.preview_running() or value('show_preview')=='1') and self.preview.execution else self.execution.snapshot() if self.execution else None,'restarting':self.restarting,'api_wait':self.preview.wait_status() if self.preview_running() else self.wait_status(),'active':self.repo.run(self.active) if self.active else self.preview.repo.run(self.preview.active) if local and self.preview_running() and self.preview.active else None,'paths':{name:str(self.repo.root/path) for name,path in {'criteria':'eval/base_doc','prompt':'eval/prompt/review.md','input':'input','joined':'joined','output':'output','database':'monitoring.sqlite3'}.items()},
                    'tasks':self.repo.query('SELECT * FROM tasks ORDER BY day DESC,name LIMIT 20')}
        if action=='credentials':
            if not local:raise QualityError('로그인 설정은 서버 PC에서 진행하세요.',403)
            from quality.login_credentials import status
            return status(self.repo)
        if action=='daily-status':return self.daily_status()
        if action=='manual-source':
            if not local:raise QualityError('로컬 경로는 서버 PC 관리자만 확인할 수 있습니다.',403)
            run=self.repo.run(value('id'))
            return {'day':run['day'],'version':run['version'],'ag_path':str(self.repo.file(run['input_path'])) if run.get('input_path') else '', 'aicc_path':str(self.repo.file(run['aicc_path'])) if run.get('aicc_path') else ''}
        if action=='overview-statistics':
            from quality.overview_metrics import for_run
            run=self.repo.run(value('id'));key=('overview',run['id'],run['updated_at'])
            if key not in self.analysis_cache:
                if len(self.analysis_cache)>=6:self.analysis_cache.pop(next(iter(self.analysis_cache)))
                self.analysis_cache[key]=for_run(self.repo,run)
            return self.analysis_cache[key]
        if action=='analysis-summary':
            from quality.analysis_view import selected_analysis
            run=self.repo.run(value('id'));key=(run['id'],run['updated_at'])
            if key not in self.analysis_cache:
                if len(self.analysis_cache)>=6:self.analysis_cache.pop(next(iter(self.analysis_cache)))
                self.analysis_cache[key]=selected_analysis(self.repo,run)
            return self.analysis_cache[key]
        if action=='cumulative':
            from quality.analysis_view import cumulative
            scope='manual' if value('scope')=='manual' else 'daily';order='day' if value('order')=='day' else 'history'
            kinds="('manual')" if scope=='manual' else "('daily','legacy')"
            revision=self.repo.query("SELECT id,updated_at FROM runs WHERE analysis_kind IN "+kinds+" AND status IN ('complete','partial') ORDER BY rowid DESC")
            key=(scope,order,value('version'),tuple((r['id'],r['updated_at']) for r in revision))
            if key not in self.trend_cache:
                if len(self.trend_cache)>=4:self.trend_cache.pop(next(iter(self.trend_cache)))
                self.trend_cache[key]=cumulative(self.repo,value('version'),scope=scope,order=order)
            return self.trend_cache[key]
        if action=='failures':return self.failures(value('id'))
        if action=='runs':
            day=value('day')
            if day:day=date.fromisoformat(day).isoformat()
            rows=self.repo.query('SELECT * FROM runs'+(' WHERE day=?' if day else '')+' ORDER BY created_at DESC,rowid DESC LIMIT 365',(day,) if day else ())
            return {'runs':[{**r,'join_stats':json.loads(r['join_stats']) if r.get('join_stats') else None} for r in self.scoped_runs(rows,value('scope'))]}
        if action=='calls':
            ident=value('id');self.repo.run(ident);offset=max(0,int(value('offset','0')));label=value('label')
            rows=self.repo.query('SELECT call_id,sheet,label,status,payload FROM judgments WHERE run_id=? ORDER BY rowid',(ident,))
            if label:rows=[r for r in rows if r['label']==label or label in ('failed','pending','excluded') and r['status']==label]
            return {'total':len(rows),'offset':offset,'calls':[{**r,'payload':json.loads(r['payload'])} for r in rows[offset:offset+50]]}
        if action in ('overview','conversation'):
            run=self.repo.run(value('id'));source,parsed,timing=self.report_source(run)
            path=self.timed_output(run) if run.get('output_path') else source
            offset=max(0,int(value('offset','0')))
            if action=='overview':
                judgments=self.repo.query('SELECT call_id,label FROM judgments WHERE run_id=?',(run['id'],))
                return overview(path,parsed,offset,value('label'),{r['call_id']:r['label'] for r in judgments})
            call=next((c for c in parsed['calls'] if c['call_id']==value('call_id')),None)
            if not call:raise QualityError('대화를 찾을 수 없습니다.',404)
            if value('compact')=='1':
                from quality.conversation_view import compact
                rows=self.repo.query('SELECT payload FROM judgments WHERE run_id=? AND call_id=?',(run['id'],call['call_id']))
                return compact(path,call,json.loads(rows[0]['payload']) if rows else None,not bool(run.get('ag_only')))
            result=detail(path,call,offset)
            judgments=self.repo.query('SELECT payload FROM judgments WHERE run_id=? AND call_id=?',(run['id'],call['call_id']))
            result.update(payload=json.loads(judgments[0]['payload']) if judgments else None,intervals=[] if run.get('ag_only') else intervals(call),show_timing=not bool(run.get('ag_only')))
            return result
        if action=='dashboard':
            all_runs=self.repo.query("SELECT * FROM runs WHERE status IN ('complete','partial','cancelled','test_complete','failed') AND stats IS NOT NULL ORDER BY created_at DESC,rowid DESC")
            active_rows=self.repo.query("SELECT * FROM runs WHERE status IN ('reviewing','cancelling','writing') AND input_path IS NOT NULL ORDER BY created_at DESC,rowid DESC")
            for active in active_rows:
                judgments=[json.loads(row['payload']) for row in self.repo.query('SELECT payload FROM judgments WHERE run_id=?',(active['id'],))]
                stats=stats_for(judgments);stats['total']=active.get('source_total') or active['total'];stats['pending']=max(0,active['total']-len(judgments));stats['excluded']=max(0,stats['total']-active['total'])
                active['stats']=json.dumps(stats);active['live']=True
            all_runs=active_rows+all_runs
            all_runs=self.scoped_runs(all_runs,value('scope'))
            runs=[r for r in all_runs if not r.get('review_limit') and r['status'] in ('complete','partial')]
            history_key=tuple(r['id'] for r in runs[:1000])
            if value('version'):runs=[r for r in runs if r['version']==value('version')]
            latest={}
            for run in runs:latest.setdefault((run['day'],run['version']),run)
            records=list(latest.values());selected=next((r for r in all_runs if r['id']==value('id')),None) or next((r for r in records if r['day']==value('day')),None) or (records[0] if records and not value('day') else None)
            if value('scope') and not value('id'):
                selected=next((r for r in all_runs if (not value('day') or r['day']==value('day')) and (not value('version') or r['version']==value('version'))),None)
            if selected is None and not records:selected=next((r for r in all_runs if (not value('day') or r['day']==value('day')) and (not value('version') or r['version']==value('version'))),None)
            trend={}
            for run in records:
                s=json.loads(run['stats']);entry=trend.setdefault(run['day'],{'day':run['day'],'good':0,'bad':0,'failed':0,'no_dialogue':0,'versions':[]})
                entry['versions'].append(run['version'])
                for key in ('good','bad','failed','no_dialogue'):entry[key]+=s.get(key,0)
                entry['total']=entry.get('total',0)+(s.get('total') or run.get('source_total') or run.get('total') or 0)
                entry['bad_rate']=round(entry['bad']/entry['total']*100,2) if entry['total'] else 0
            insights=None
            if selected:
                key=(selected['id'],selected['updated_at'],history_key)
                insights=self.insight_cache.get(key)
                if insights is None:
                    insights=build_insights(self.repo,selected)
                    if len(self.insight_cache)>=4:self.insight_cache.pop(next(iter(self.insight_cache)))
                    self.insight_cache[key]=insights
            selected_stats=None
            if selected:
                stats_key=(selected['id'],selected['updated_at'])
                selected_stats=self.stats_cache.get(stats_key)
                if selected_stats is None:
                    selected_stats=json.loads(selected['stats'])
                    if 'detail_labels' not in selected_stats:selected_stats=stats_for([json.loads(r['payload']) for r in self.repo.query('SELECT payload FROM judgments WHERE run_id=?',(selected['id'],))])
                    if len(self.stats_cache)>=4:self.stats_cache.pop(next(iter(self.stats_cache)))
                    self.stats_cache[stats_key]=selected_stats
            timing=self.report_source(selected)[2] if selected and not selected.get('ag_only') else None
            return {'run':{**selected,'stats':selected_stats} if selected else None,'timing':timing,'insights':insights,'trend':sorted(trend.values(),key=lambda r:r['day'])[-14:],
                    'versions':sorted({r['version'] for r in self.repo.query('SELECT DISTINCT version FROM runs')}),'days':sorted({r['day'] for r in all_runs},reverse=True)}
        if action=='criteria':
            from quality.criteria_files import listing
            prompt=self.repo.root/'eval/prompt/review.md'
            return {**listing(self.repo.root),'prompt':prompt.read_text(encoding='utf-8') if prompt.exists() else ''}
        raise QualityError('Not found',404)

    def post(self,action,body,local):
        if action=='start-range':
            if not isinstance(body,dict):raise QualityError('요청 형식을 확인하세요.')
            start=date.fromisoformat(body.get('start_day','')).isoformat();end=date.fromisoformat(body.get('end_day','')).isoformat()
            if start>end or end>self.clock().date().isoformat():raise QualityError('시작·종료일을 확인하세요. 미래 날짜는 선택할 수 없습니다.')
            return self.begin(start,'all','pipeline',review_limit=body.get('review_limit',0),ag_only=False,end_day=end)
        if not local:raise QualityError('분석 실행과 설정 변경은 서버 PC에서 진행하세요.',403)
        if not isinstance(body,dict):raise QualityError('요청 형식을 확인하세요.')
        if action in ('credentials','credentials/delete'):
            if self.active or self.operation.get('status')=='running' or self.criteria_refreshing:raise QualityError('작업 완료 후 로그인 정보를 변경하세요.',409)
            from quality.login_credentials import save,delete
            return delete(self.repo,body.get('site')) if action.endswith('/delete') else save(self.repo,body)
        if action=='start-preview':return self.start_preview()
        if action=='clear-preview':self.clear_preview();return {'ok':True}
        if action=='start-day':return self.start_selected(body.get('day',''),body.get('version',''))
        if action=='restart-daily':return self.restart_daily()
        if action in ('pause','resume','cancel') and self.preview_running():return self.preview.post(action,body,local)
        if action in ('pause','resume'):
            with self.lock:
                if not self.execution or self.execution.finished or self.restarting:raise QualityError('진행 중인 분석이 없습니다.',409)
                if action=='pause':self.execution.pause()
                else:self.execution.resume()
                return self.execution.snapshot()
        if action=='retry-daily':return self.operation_start('daily_retry')
        if action=='refresh-criteria':return self.operation_start('criteria')
        if action in ('connect','verify','connect-aicc'):return self.operation_start('aicc_login' if action=='connect-aicc' else 'login' if action=='connect' else 'version')
        if action=='settings':
            settings=self.repo.settings();enabled=body.get('schedule_enabled')
            if not isinstance(enabled,bool):raise QualityError('예약 사용 여부를 확인하세요.')
            workers=body.get('workers',settings['workers'])
            if workers not in (1,2,3,4):raise QualityError('동시 검수 수는 1~4로 지정하세요.')
            schedule_time=body.get('schedule_time',settings.get('schedule_time','23:50'))
            if not isinstance(schedule_time,str) or not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d',schedule_time):raise QualityError('검수 시작 시간을 HH:MM 형식으로 입력하세요.')
            settings.update(schedule_enabled=enabled,workers=workers,schedule_time=schedule_time);atomic_json(self.repo.root/'settings.json',settings);return {'ok':True}
        if action=='start-local':
            paths=[]
            for field,suffix in (('ag_path','.xlsx'),('aicc_path','.csv')):
                raw=body.get(field)
                if field=='aicc_path' and (raw is None or isinstance(raw,str) and not raw.strip()):continue
                if not isinstance(raw,str) or not raw.strip():raise QualityError('보이스봇 XLSX 및 선택한 U+ CSV의 전체 경로를 확인하세요.')
                path=Path(raw.strip().strip('"'))
                if not path.is_absolute() or path.suffix.lower()!=suffix or not path.is_file():raise QualityError('서버 PC에서 읽을 수 있는 '+suffix+' 파일의 전체 경로를 확인하세요.')
                if not 0<path.stat().st_size<=100*1024**2:raise QualityError('원본 파일은 비어 있지 않은 100MB 이하 파일이어야 합니다.')
                paths.append(path.resolve())
            from quality.local_source import describe
            source=describe(paths[0],body.get('day',''),body.get('version',''))
            if len(paths)>1:read_aicc(paths[1])
            return self.begin(source['day'],source['version'],'review',force=body.get('force') is True,review_limit=body.get('review_limit',0),local_paths=paths,analysis_kind='manual',ag_only=len(paths)==1,end_day=source['end_day'])
        if action=='start':return self.begin(body.get('day',''),body.get('version',''),body.get('mode','pipeline'),body.get('source_run'),body.get('force') is True,body.get('review_limit',0))
        if action=='cancel':
            with self.lock:
                if body.get('id') and self.active!=body['id']:raise QualityError('중단할 작업이 현재 실행과 다릅니다.',409)
                if self.active and self.repo.run(self.active)['status']!='writing':
                    self.cancel.set()
                    if self.execution:self.execution.resume()
                    self.repo.update(self.active,status='cancelling')
            return {'ok':True}
        if action=='prompt':
            content=body.get('text')
            if self.preview_running() or self.active or self.operation.get('status')=='running' or self.criteria_refreshing:raise QualityError('검수 작업이 끝난 뒤 프롬프트를 변경하세요.',409)
            if not isinstance(content,str) or not content.strip() or len(content)>80000:raise QualityError('검수 프롬프트는 1~80,000자로 입력하세요.')
            path=self.repo.root/'eval/prompt/review.md';archive=self.repo.root/'eval/prompt/archive';archive.mkdir(exist_ok=True)
            if path.exists():shutil.copyfile(path,archive/(self.clock().strftime('%Y%m%d_%H%M%S')+'_'+secrets.token_hex(3)+'.md'))
            temp=path.with_suffix('.md.tmp');temp.write_text(content,encoding='utf-8');os.replace(temp,path);return {'ok':True}
        raise QualityError('Not found',404)

    def download(self,query):
        if query.get('preview',[''])[0]=='1':
            if not self.preview:raise QualityError('임시 테스트 결과가 없습니다.',404)
            return self.preview.download({k:v for k,v in query.items() if k!='preview'})
        ident=query.get('id',[''])[0];kind=query.get('kind',['output'])[0]
        if kind=='criterion':
            relative=query.get('file',[''])[0]
            path=self.repo.file(relative)
            if not path.is_relative_to(self.repo.root/'eval/base_doc'):raise QualityError('기준 문서를 찾을 수 없습니다.',404)
        else:
            run=self.repo.run(ident)
            fields={'input':('input_path','input'),'output':('output_path','output'),'aicc':('aicc_path','input'),'joined':('joined_path','joined')}
            if kind not in fields:raise QualityError('지원하지 않는 파일 종류입니다.',404)
            field,folder=fields[kind];relative=run.get(field)
            if not relative:raise QualityError('아직 생성되지 않은 파일입니다.',404)
            path=self.repo.file(relative)
            if not path.is_relative_to(self.repo.root/folder):raise QualityError('잘못된 파일 경로입니다.',404)
            if kind=='joined':
                original,parsed,_=self.report_source(run)
                stamp=hashlib.sha256((str(original)+str(original.stat().st_mtime_ns)+'speech-headers-1').encode()).hexdigest()[:16]
                target=self.repo.root/'joined'/'exports'/(original.stem+'_'+stamp+'.xlsx')
                path=export_with_timing(original,target,parsed)
            if kind=='output':
                path=self.timed_output(run)
                return path,mimetypes.guess_type(path.name)[0] or 'application/octet-stream',Path(run['output_path']).stem+'_발화텀.xlsx'
        return path,mimetypes.guess_type(path.name)[0] or 'application/octet-stream',path.name

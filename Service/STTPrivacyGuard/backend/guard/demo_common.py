"""Isolated, auditable execution and a real report for synthetic demonstrations."""
import html,json,uuid
from datetime import datetime
from pathlib import Path
from . import VERSION,APP_NAME


class DemoSession:
    def __init__(self,base,scenario,parameters):
        self.folder=Path(base).resolve()/('시연_'+datetime.now().strftime('%Y%m%d_%H%M%S')+'_'+uuid.uuid4().hex[:8])
        self.folder.mkdir(parents=True,exist_ok=False)
        self.scenario,self.parameters=scenario,parameters
        self.frames=[];self.stage=0;self.report_path=self.folder/'가상시연_보고서.txt'
        self.write_state('ready')

    def write_state(self,status,error=''):
        value={'simulation':True,'program':APP_NAME,'version':VERSION,'scenario':self.scenario,
               'parameters':self.parameters,'completed_steps':self.stage,'status':status,'error':error}
        path=self.folder/'시연상태.json';temp=path.with_suffix('.tmp')
        temp.write_text(json.dumps(value,ensure_ascii=False,indent=2),'utf-8');temp.replace(path)

    def perform(self,index,cancel):
        if index!=self.stage:raise ValueError('시연 단계 순서를 확인하세요.')
        try:
            if cancel.is_set():raise InterruptedError('시연을 취소했습니다.')
            self.write_state('running')
            frame=(self.prepare,self.process,self.review,self.export)[index](cancel)
            if cancel.is_set():raise InterruptedError('현재 단계 종료 후 시연을 취소했습니다.')
            if index==3:
                self.report_path.with_name('가상시연_보고서.pending.txt').replace(self.report_path)
                (self.folder/'가상시연_기록.pending.json').replace(self.folder/'가상시연_기록.json')
            self.frames.append(frame);self.stage+=1
            self.write_state('complete' if self.stage==4 else 'waiting')
            return frame
        except Exception as exc:
            self.write_state('cancelled' if isinstance(exc,InterruptedError) else 'failed',str(exc))
            raise

    def receipt(self,frame,artifacts):
        frames=self.frames+[frame]
        lines=['가상 자료 · 실제 처리 기능 시연',APP_NAME+' · v'+VERSION,
               '보고·교육용 가상 자료이며 실제 고객 자료나 운영 성과가 아닙니다.',
               '체험 기준: '+json.dumps(self.parameters,ensure_ascii=False),'']
        for i,item in enumerate(frames,1):lines.extend([str(i)+'. '+item['caption'],item['detail'],''])
        lines+=['실제 생성 파일']+[Path(path).resolve().relative_to(self.folder).as_posix() for path in artifacts]
        self.report_path.with_name('가상시연_보고서.pending.txt').write_text('\n'.join(lines),'utf-8-sig')
        (self.folder/'가상시연_기록.pending.json').write_text(json.dumps({'simulation':True,'version':VERSION,'scenario':self.scenario,'parameters':self.parameters,'steps':frames},ensure_ascii=False,indent=2),'utf-8')


def frame(caption,detail,before='',after=''):
    return {'caption':caption,'detail':detail,'before':before,'after':after or detail}

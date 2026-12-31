"""Collect explicitly selected conversation pages, then publish one complete CSV."""
import csv,hashlib,io,re,time,os,tempfile
from pathlib import Path
from .aicc import read_aicc
from .aicc_download import receive_download


def visible_one(candidates,label,optional=False):
    items=[x for group in candidates for x in group.all() if x.is_visible()]
    if len(items)==1:return items[0]
    if not items and optional:return None
    raise ValueError('U+ '+label+' 버튼을 하나로 확인할 수 없습니다.')


class Pager:
    def __init__(self,page,cancel=None,log=lambda *a,**k:None):self.page=page;self.cancel=cancel;self.log=log
    def cancelled(self):
        if self.cancel and self.cancel.is_set():raise InterruptedError('U+ 페이지 수집을 중단했습니다.')
    def total_pages(self):
        scope=getattr(self,'anchor',None)
        if scope is None:return None
        for _ in range(5):
            scope=scope.locator('..')
            value=scope.inner_text(timeout=2000)
            # Only explicit pagination totals, never the largest visible page button.
            match=re.search(r'(?:총\s*([\d,]+)\s*(?:건|개|대화))|(?:[\d,]+\s*[-–~]\s*[\d,]+\s*(?:/|of)\s*([\d,]+))',value,re.I)
            if match:
                count=int((match.group(1) or match.group(2)).replace(',',''))
                return max(1,(count+99)//100)
            match=re.search(r'(?:총\s*(\d+)\s*페이지)|(?:\d+\s*/\s*(\d+)\s*페이지)',value)
            if match:return int(match.group(1) or match.group(2))
        return None

    def signature(self):
        return '\n'.join(self.page.get_by_role('row').all_text_contents())
    def settle(self,before=None):
        self.cancelled()
        try:self.page.wait_for_load_state('networkidle',timeout=15000)
        except Exception as error:
            if type(error).__name__!='TimeoutError':raise
        deadline=time.monotonic()+30;last=None;stable=0
        while time.monotonic()<deadline:
            self.cancelled();value=self.signature()
            if value and (before is None or value!=before):
                stable=stable+1 if value==last else 0
                if stable>=2:return
            last=value;self.page.wait_for_timeout(250)
        raise ValueError('U+ 다음 페이지의 상담 목록이 갱신되지 않았습니다. 부분 CSV는 최종 파일로 사용하지 않습니다.')
    def size100(self):
        self.cancelled();pattern=re.compile(r'^100\s*개씩\s*보기$')
        for select in self.page.locator('select').all():
            option=select.get_by_role('option',name=pattern)
            if select.is_visible() and option.count()==1:
                self.anchor=select;select.select_option(label=option.inner_text());self.settle();return
        chooser=visible_one([self.page.get_by_role('button',name=re.compile(r'^(10|50|100)\s*개씩\s*보기$')),self.page.get_by_role('combobox',name=re.compile(r'(10|50|100)\s*개씩\s*보기'))],'페이지당 건수',optional=True)
        if chooser is None:chooser=visible_one([self.page.get_by_text(re.compile(r'^(10|50|100)\s*개씩\s*보기$'),exact=True)],'페이지당 건수')
        self.anchor=chooser
        if not pattern.fullmatch(chooser.inner_text().strip()):
            chooser.click(timeout=10000)
            option=visible_one([self.page.get_by_role('option',name=pattern)],'100개씩 보기',optional=True)
            if option is None:option=visible_one([self.page.get_by_text(pattern,exact=True)],'100개씩 보기')
            option.click(timeout=10000)
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            selected=[x for group in (self.page.get_by_role('button',name=pattern),self.page.get_by_role('combobox',name=pattern)) for x in group.all() if x.is_visible()]
            if selected or any(x.is_visible() for x in self.page.get_by_text(pattern,exact=True).all()):self.settle();return
            self.page.wait_for_timeout(250)
        raise ValueError('U+ 페이지당 100개 선택을 확인하지 못했습니다.')
    def header(self):
        # A download event may arrive before the reason modal has unmounted.
        # Wait until the table is accessible again before clearing selection.
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            self.cancelled()
            items=[x for x in self.page.get_by_role('columnheader').get_by_role('checkbox').all() if x.is_visible()]
            if len(items)==1:return items[0]
            self.page.wait_for_timeout(250)
        raise ValueError('U+ 현재 페이지 전체 선택을 확인하지 못했습니다. 다운로드 팝업 종료·표 로딩 상태를 확인하세요.')
    def select(self):
        self.cancelled();header=self.header()
        if header.is_checked():header.uncheck(timeout=10000)
        header.check(timeout=10000)
        button=self.page.get_by_role('button',name='대화록 다운로드',exact=True)
        deadline=time.monotonic()+30
        while time.monotonic()<deadline:
            self.cancelled()
            if button.is_enabled():return button
            self.page.wait_for_timeout(250)
        raise ValueError('U+ 현재 페이지 선택 후 다운로드 버튼이 활성화되지 않았습니다.')
    def clear(self):
        header=self.header()
        if header.is_checked():header.uncheck(timeout=10000)
    def next(self,count):
        self.cancelled()
        pattern=re.compile(r'^(?:>|›|다음(?:\s*페이지)?(?:로)?(?:\s*이동)?|Next|Next\s*page|Go to next page)$',re.I)
        button=None;scope=getattr(self,'anchor',None)
        # Prefer the pagination group beside the page-size control. A page may
        # also have date navigation and a separate last-page control.
        if scope is not None:
            for _ in range(8):
                scope=scope.locator('..')
                candidates=[x for x in scope.get_by_role('button',name=pattern).all() if x.is_visible()]
                if not candidates:
                    candidates=[x for x in scope.locator('button:has(svg[data-testid="KeyboardArrowRightIcon"]), button:has(svg[data-testid="NavigateNextIcon"]), button:has(svg.lucide-chevron-right)').all() if x.is_visible() and not re.search(r'개씩\s*보기',x.inner_text(timeout=1000))]
                if len(candidates)==1:button=candidates[0];break
                if len(candidates)>1:break
        if button is None:
            candidates=[x for x in self.page.get_by_role('button',name=pattern).all() if x.is_visible()]
            if len(candidates)>1:
                controls=[]
                for item in candidates[:8]:
                    controls.append({'text':item.inner_text(timeout=1000)[:40],'aria':item.get_attribute('aria-label'),'title':item.get_attribute('title'),'box':item.bounding_box(),'svg':item.locator('svg').evaluate_all('(items)=>items.map(x=>({class:x.getAttribute("class"),testid:x.getAttribute("data-testid"),paths:Array.from(x.querySelectorAll("path")).map(p=>p.getAttribute("d"))}))')})
                self.log('aicc_pagination_controls',controls=controls)
            button=visible_one([self.page.get_by_role('button',name=pattern)],'다음 페이지',optional=True)
        if button is None:
            icons=self.page.locator('button:has(svg[data-testid="KeyboardArrowRightIcon"]), button:has(svg[data-testid="NavigateNextIcon"]), button:has(svg.lucide-chevron-right)')
            items=[x for x in icons.all() if x.is_visible()]
            if len(items)>1:
                self.log('aicc_pagination_icon_controls',controls=[{'text':x.inner_text(timeout=1000)[:40],'aria':x.get_attribute('aria-label'),'class':x.get_attribute('class'),'box':x.bounding_box()} for x in items[:8]])
            button=visible_one([icons],'다음 페이지',optional=True)
        if button is None:
            raise ValueError('U+ 다음 페이지 버튼을 찾지 못했습니다. 전체 수집 여부를 확인할 수 없습니다.')
        if not button.is_enabled() or button.get_attribute('aria-disabled')=='true':return False
        before=self.signature();button.click(timeout=10000);self.settle(before);return True


def csv_rows(path):
    raw=path.read_bytes()
    for encoding in (['utf-16'] if raw.startswith((b'\xff\xfe',b'\xfe\xff')) else ['utf-8-sig','cp949']):
        try:text=raw.decode(encoding);break
        except UnicodeDecodeError:continue
    else:raise ValueError('U+ CSV 인코딩을 확인하세요.')
    try:delimiter=csv.Sniffer().sniff(text[:8192],delimiters=',\t;').delimiter
    except csv.Error:delimiter=','
    reader=csv.DictReader(io.StringIO(text,newline=''),delimiter=delimiter)
    fields=[str(x).strip().lstrip('\ufeff') for x in reader.fieldnames or []];reader.fieldnames=fields
    rows=[row for row in reader if any(row.values())]
    return fields,rows


def collect(context,page,target,cancel,log,pager=None,download=receive_download,control=None,target_ids=None):
    target=Path(target);target.parent.mkdir(parents=True,exist_ok=True)
    parts=target.parent/(target.stem+'-pages');parts.mkdir(exist_ok=True)
    pager=pager or Pager(page,cancel,log)
    if control:control.checkpoint()
    pager.size100()
    total_pages=pager.total_pages() if hasattr(pager,'total_pages') else None
    header=None;rows=[];by_id={};seen_pages=set();seen_ids=set();size=0;started=control.elapsed(0) if control else time.monotonic()
    for number in range(1,501):
        if cancel and cancel.is_set():raise InterruptedError('U+ 페이지 수집을 중단했습니다.')
        if control:control.checkpoint()
        elapsed=(control.elapsed(0) if control else time.monotonic())-started
        if elapsed>3300:raise ValueError('U+ 전체 페이지 수집 제한 시간을 초과했습니다.')
        log('aicc_page_started',page=number,total_pages=total_pages)
        if control:
            with control.work():
                button=pager.select();item=download(context,page,button,cancel,log)
        else:
            button=pager.select();item=download(context,page,button,cancel,log)
        if not item.suggested_filename.lower().endswith('.csv'):raise ValueError('U+가 CSV 대신 다른 형식을 반환했습니다.')
        part=parts/f'page-{number:04d}.csv';item.save_as(part)
        if item.failure():raise ValueError(f'U+ {number}페이지 CSV 수신에 실패했습니다.')
        read_aicc(part);fields,current=csv_rows(part)
        if header is None:header=fields
        if fields!=header:raise ValueError('U+ 페이지별 CSV 컬럼이 달라 합칠 수 없습니다.')
        ids={row['대화ID'].strip() for row in current};fingerprint=hashlib.sha256('\n'.join(sorted(ids)).encode()).hexdigest()
        if fingerprint in seen_pages:raise ValueError('U+ 같은 페이지가 반복 수집되었습니다. 부분 CSV는 조인하지 않습니다.')
        seen_pages.add(fingerprint);seen_ids.update(ids);size+=part.stat().st_size
        if size>100*1024**2:raise ValueError('U+ CSV 합계가 100MB를 초과했습니다. 조회 기간을 나누세요.')
        groups={}
        for row in current:groups.setdefault(row['대화ID'].strip(),[]).append(row)
        by_id.update(groups)
        rows=[row for group in by_id.values() for row in group]
        if len(rows)>500000:raise ValueError('U+ 발화가 500,000행을 초과했습니다. 조회 기간을 나누세요.')
        log('aicc_page_collected',page=number,total_pages=total_pages,page_conversations=len(ids),unique_conversations=len(seen_ids),rows=len(rows))
        if control:control.checkpoint()
        pager.clear()
        if target_ids and set(target_ids)<=seen_ids:break
        if not pager.next(len(ids)):break
    else:raise ValueError('U+ 500페이지 제한을 초과했습니다. 조회 기간을 나누세요.')
    if target_ids:rows=[row for row in rows if row['대화ID'].strip() in set(target_ids)]
    # Full traversal, or an explicitly limited test with the collected matching IDs.
    name=None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8-sig',newline='',dir=target.parent,suffix='.csv',delete=False) as stream:
            name=Path(stream.name);writer=csv.DictWriter(stream,fieldnames=header);writer.writeheader();writer.writerows(rows)
        read_aicc(name)
        if cancel and cancel.is_set():raise InterruptedError('U+ CSV 병합을 중단했습니다.')
        os.replace(name,target)
    finally:
        if name:name.unlink(missing_ok=True)
    return {'pages':number,'conversations':len(seen_ids),'rows':len(rows)}

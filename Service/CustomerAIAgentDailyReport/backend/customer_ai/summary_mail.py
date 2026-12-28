"""Compact saved-report email preview. Formatting only; no model/API calls."""
from datetime import date
from email.message import EmailMessage
from email.utils import format_datetime
from html import escape
import os
import re
from urllib.parse import urlsplit,urlunsplit,urlencode
from .config import now

DEFAULT_WORKSPACE_URL='http://10.166.102.176:8080'
FONT="'맑은 고딕','Malgun Gothic',Arial,sans-serif"

def report_url(day):
    day=date.fromisoformat(str(day)).isoformat()
    base=os.environ.get('VOICEBOT_WORKSPACE_PUBLIC_URL',DEFAULT_WORKSPACE_URL).strip()
    parsed=urlsplit(base)
    if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or parsed.query or parsed.fragment or any(c.isspace() for c in base):
        raise ValueError('공유 URL 설정(VOICEBOT_WORKSPACE_PUBLIC_URL)을 확인해 주세요.')
    if parsed.hostname in ('localhost','127.0.0.1','::1'):raise ValueError('메일 링크에는 직원이 접속할 수 있는 공유 서버 주소를 설정해 주세요.')
    _=parsed.port
    return urlunsplit((parsed.scheme,parsed.netloc,parsed.path.rstrip('/')+'/customer-ai-report/report',urlencode({'date':day}),''))

def summary_items(report):
    raw=report.get('summary')
    if not isinstance(raw,list):raise ValueError('오늘 리포트에 저장된 요약이 없습니다. 리포트를 먼저 생성해 주세요.')
    rows=[]
    for item in raw:
        if not isinstance(item,str):continue
        text=' '.join(item.split())
        if not text or text in rows:continue
        if len(text)>320:
            text=text[:319].rstrip()+'…'
        rows.append(text)
        if len(rows)==3:break
    if not rows:raise ValueError('오늘 리포트에 저장된 요약이 없습니다. 리포트를 먼저 생성해 주세요.')
    return rows

def brief_text(value,limit):
    text=' '.join(str(value or '').split())
    sentence=re.split(r'(?<=[.!?。])\s+',text,maxsplit=1)[0]
    return sentence if len(sentence)<=limit else sentence[:limit-1].rstrip()+'…'

def news_items(report,section='updates'):
    sources={s.get('id'):s for s in report.get('sources',[]) if isinstance(s,dict)}
    groups={};seen=set()
    for item in report.get(section,[]):
        if not isinstance(item,dict):continue
        company=' '.join(str(item.get('company') or '').split());title=brief_text(item.get('title'),100)
        source=sources.get(item.get('source_id'),{});url=str(source.get('url') or '')
        try:
            parsed=urlsplit(url)
            if parsed.scheme not in ('http','https') or not parsed.hostname or parsed.username or parsed.password or any(c.isspace() for c in url):continue
            _=parsed.port
        except ValueError:continue
        if not company or not title:continue
        key=(company,title,url)
        if key in seen:continue
        seen.add(key)
        if company not in groups:
            if len(groups)==6:continue
            groups[company]=[]
        if len(groups[company])==2:continue
        groups[company].append({'title':title,'detail':brief_text(item.get('detail') or item.get('change'),180),'url':url})
    return groups

def section_cards(groups,font,kind,empty_message):
    cards=[]
    for company,entries in groups.items():
        details=[]
        for index,item in enumerate(entries):
            divider='border-top:1px solid #eee7f3;' if index else ''
            detail=f'<p style="margin:7px 0 10px;font-size:14px;line-height:25px;color:#57505e;{font}">{escape(item["detail"])}</p>' if item['detail'] else ''
            details.append(f'<tr><td style="padding:16px 20px;{divider}{font}"><p style="margin:0;font-size:15px;line-height:25px;color:#33243e;{font}"><strong>{escape(item["title"])}</strong></p>{detail}<a href="{escape(item["url"],quote=True)}" style="font-size:13px;line-height:22px;color:#7952a6;text-decoration:underline;{font}">근거 링크 ↗</a></td></tr>')
        cards.append(f'<table role="presentation" data-{kind}-card="true" width="100%" cellpadding="0" cellspacing="0" border="0" style="width:100%;border:1px solid #ddd0eb;border-radius:12px;background:#ffffff;{font}"><tr><td bgcolor="#eee5f7" style="padding:16px 20px;border-left:5px solid #7952a6;background:#eee5f7;{font}"><h3 style="margin:0;font-size:20px;font-weight:bold;line-height:30px;color:#573176;{font}">{escape(company)}</h3></td></tr>{"".join(details)}</table><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr><td height="18" style="height:18px;font-size:1px;line-height:18px;">&nbsp;</td></tr></table>')
    if not groups:cards.append(f'<p style="margin:0 0 18px;font-size:14px;line-height:25px;{font}">{escape(empty_message)}</p>')
    return ''.join(cards)


def build_summary_message(report,sender,recipient,message_id):
    day=date.fromisoformat(str(report['date'])).isoformat();items=summary_items(report);news=news_items(report);responses=news_items(report,'responses');url=report_url(day)
    title=f'[데일리 리포트] 고객 AI Agent 최근 소식 · {day}'
    message=EmailMessage();message['Subject']=title
    message['From']=sender;message['To']=recipient;message['Date']=format_datetime(now());message['Message-ID']=message_id
    lines=[title,'','핵심 요약','']
    for i,text in enumerate(items,1):lines.extend([f'{i}. {text}',''])
    lines.extend(['고객 AI Agent 최근 소식',''])
    for company,entries in news.items():
        lines.append("【"+company+"】")
        for item in entries:lines.extend(['- '+item['title'],item['detail'],'근거 링크: '+item['url'],''])
    if not news:lines.extend(['출처로 확인된 최근 소식이 없습니다.',''])
    lines.extend(['타사 콜센터 대응 방식',''])
    for company,entries in responses.items():
        lines.append('【'+company+'】')
        for item in entries:lines.extend(['- '+item['title'],item['detail'],'근거 링크: '+item['url'],''])
    if not responses:lines.extend(['출처로 확인된 타사 콜센터 대응 소식이 없습니다.',''])
    lines.append('전체 리포트 보기: '+url)
    message.set_content('\n'.join(lines))
    font=f'font-family:{FONT};'
    paragraphs=''.join(f'<tr><td style="{font}padding:0 0 18px;color:#333333;font-size:15px;line-height:26px;word-break:keep-all;overflow-wrap:anywhere;"><strong style="color:#7952a6;">{i}.</strong>&nbsp; {escape(text)}</td></tr>' for i,text in enumerate(items,1))
    news_html=section_cards(news,font,'agent','출처로 확인된 최근 소식이 없습니다.')
    responses_html=section_cards(responses,font,'response','출처로 확인된 타사 콜센터 대응 소식이 없습니다.')
    html=f'''<!doctype html><html lang="ko"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"></head>
<body style="margin:0;padding:24px 12px;background:#f7f5fa;{font}">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"><tr><td align="center">
<table role="presentation" width="640" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:640px;background:#ffffff;border:1px solid #e6deee;{font}">
<tr><td style="padding:28px 28px 20px;{font}border-top:5px solid #7952a6;"><h1 style="margin:0;font-size:21px;line-height:33px;color:#33243e;{font}">{escape(title)}</h1></td></tr>
<tr><td style="padding:12px 28px 4px;{font}"><h2 style="margin:0 0 20px;font-size:17px;line-height:26px;color:#33243e;{font}">핵심 요약</h2><table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">{paragraphs}</table></td></tr>
<tr><td style="padding:20px 28px 4px;border-top:1px solid #eee7f3;{font}"><h2 style="margin:0 0 20px;font-size:17px;line-height:26px;color:#33243e;{font}">고객 AI Agent 최근 소식</h2>{news_html}</td></tr>
<tr><td style="padding:20px 28px 4px;border-top:1px solid #eee7f3;{font}"><h2 style="margin:0 0 20px;font-size:17px;line-height:26px;color:#33243e;{font}">타사 콜센터 대응 방식</h2>{responses_html}</td></tr>
<tr><td style="padding:6px 28px 28px;{font}"><a href="{escape(url,quote=True)}" style="display:inline-block;padding:12px 22px;background:#7952a6;border:1px solid #7952a6;color:#ffffff;text-decoration:none;font-size:15px;font-weight:bold;line-height:22px;{font}">전체 리포트 보기 ↗</a></td></tr>
</table></td></tr></table></body></html>'''
    message.add_alternative(html,subtype='html')
    return message

# Existing test-button API stays compatible; both send paths share one template.
build_test_summary=build_summary_message


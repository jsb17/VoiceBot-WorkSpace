from bs4 import BeautifulSoup
from customer_ai.summary_mail import build_summary_message,news_items,report_url
from customer_ai import mailer

def report_data():
 return {'date':'2026-12-24','title':'메일에는 쓰지 않는 원래 제목','summary':['핵심 요약 내용입니다.'],
  'updates':[{'company':'가상 Agent A','title':'기능이 업데이트되었습니다.','detail':'중요한 첫 문장입니다. 긴 두 번째 문장은 메일에 넣지 않습니다.','source_id':'S1','evidence':'NEVER_INCLUDE_SOURCE_QUOTE'},
             {'company':'가상 Agent B','title':'새 서비스 소식','detail':'새 서비스의 핵심 내용입니다.','source_id':'S2'}],
  'sources':[{'id':'S1','url':'https://example.com/a?one=1&two=2','text':'NEVER_INCLUDE_SOURCE_DOCUMENT'},
             {'id':'S2','url':'https://example.com/b'}]}

def test_news_brief_evidence_links_header_and_no_footer():
 report=report_data();m=build_summary_message(report,'test@naver.com','test@lge.com','<test@naver.com>')
 html=m.get_body(preferencelist=('html',)).get_content();plain=m.get_body(preferencelist=('plain',)).get_content();soup=BeautifulSoup(html,'html.parser');text=soup.get_text(' ',strip=True)
 assert m['Subject']=='[데일리 리포트] 고객 AI Agent 최근 소식 · 2026-12-24';assert soup.h1.get_text()==m['Subject']
 for value in ('핵심 요약','가상 Agent A','가상 Agent B','중요한 첫 문장입니다.'):
  assert value in text
 for value in ('긴 두 번째 문장','NEVER_INCLUDE','테스트 발송','발송 시점','사내망에서','원래 제목'):
  assert value not in html+plain
 assert [a.get('href') for a in soup.select('a')]==['https://example.com/a?one=1&two=2','https://example.com/b',report_url(report['date'])]
 assert report_url(report['date']) not in text;assert plain.count(report_url(report['date']))==1

def test_news_without_usable_source_and_repeated_stories_are_excluded():
 report=report_data();report['updates']+=[report['updates'][0],{'company':'unsupported','title':'no proof','detail':'not included','source_id':'missing'}]
 assert len(news_items(report)['가상 Agent A'])==1;assert 'unsupported' not in news_items(report)
 report['sources'][0]['url']='javascript:alert(1)';assert '가상 Agent A' not in news_items(report)

def test_regular_and_test_paths_share_the_same_template():
 from customer_ai.summary_mail import build_test_summary
 report=report_data();normal=mailer.build_message(report,'test@naver.com','test@lge.com','<one@naver.com>');test=build_test_summary(report,'test@naver.com','test@lge.com','<two@naver.com>')
 assert normal['Subject']==test['Subject'];assert normal.get_body(preferencelist=('html',)).get_content()==test.get_body(preferencelist=('html',)).get_content()

def test_agent_news_are_grouped_into_independent_email_safe_cards():
 report=report_data();report['updates'].append({**report['updates'][0],'title':'같은 Agent의 두 번째 소식'})
 message=build_summary_message(report,'test@naver.com','test@lge.com','<cards@naver.com>')
 soup=BeautifulSoup(message.get_body(preferencelist=('html',)).get_content(),'html.parser')
 cards=soup.select('table[data-agent-card="true"]');assert len(cards)==2
 assert [card.h3.get_text() for card in cards]==['가상 Agent A','가상 Agent B']
 assert '두 번째 소식' in cards[0].get_text() and '가상 Agent B' not in cards[0].get_text()
 assert len(cards[0].select('a'))==2 and len(cards[1].select('a'))==1
 assert cards[0].find('td')['bgcolor']=='#eee5f7'

def test_agent_card_names_and_stories_are_escaped():
 report=report_data();report['updates'][0]['company']='Agent <img src=x onerror=alert(1)>'
 report['updates'][0]['title']='<script>alert(1)</script>'
 message=build_summary_message(report,'test@naver.com','test@lge.com','<escape@naver.com>')
 html=message.get_body(preferencelist=('html',)).get_content();soup=BeautifulSoup(html,'html.parser')
 assert not soup.find('img') and not soup.find('script')
 assert 'Agent <img' in soup.h3.get_text() and '&lt;script&gt;' in html

def test_call_center_response_briefs_and_sources_are_in_both_mail_parts():
 report=report_data();report['responses']=[{'company':'가상 콜센터','title':'AI 인입 대응 절차','detail':'확인된 대응 방식의 핵심입니다. 두 번째 문장은 생략합니다.','source_id':'S2','evidence':'NEVER_INCLUDE_RAW_QUOTE'}]
 m=build_summary_message(report,'test@naver.com','test@lge.com','<response@naver.com>')
 html=m.get_body(preferencelist=('html',)).get_content();plain=m.get_body(preferencelist=('plain',)).get_content();soup=BeautifulSoup(html,'html.parser')
 card=soup.select_one('table[data-response-card="true"]')
 assert card.h3.get_text()=='가상 콜센터' and card.a['href']=='https://example.com/b'
 for part in (soup.get_text(' ',strip=True),plain):
  assert '타사 콜센터 대응 방식' in part and '확인된 대응 방식의 핵심입니다.' in part
  assert '두 번째 문장은 생략' not in part and 'NEVER_INCLUDE_RAW_QUOTE' not in part
 assert plain.index('고객 AI Agent 최근 소식')<plain.index('타사 콜센터 대응 방식')<plain.index('전체 리포트 보기:')

def test_unverified_response_is_not_included_in_mail():
 report=report_data();report['responses']=[{'company':'가상 콜센터','title':'근거 없음','detail':'NO_UNGROUNDED_RESPONSE','source_id':'missing'}]
 m=build_summary_message(report,'test@naver.com','test@lge.com','<response-empty@naver.com>')
 html=m.get_body(preferencelist=('html',)).get_content()
 assert '출처로 확인된 타사 콜센터 대응 소식이 없습니다.' in html and 'NO_UNGROUNDED_RESPONSE' not in html

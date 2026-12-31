"""Compact complete conversation with native rich-text corrections preserved."""
from .report_view import detail
from .timing import intervals
from .plain_reasons import concise_bad,failure_reason

def compact(path,call,payload,show_timing=True):
    raw=detail(path,call,0,limit=None)
    indexed={row['row']:row['cells'] for row in raw['rows']};spans=raw['rich_cells']
    timing={r['bot_row']:r for r in intervals(call)} if show_timing else {}
    turn_rows=sorted(t['row'] for t in call['turns']);states={r:[] for r in turn_rows}
    for state in call.get('states',[]):
        anchor=state['row'] if state['row'] in states else next((r for r in reversed(turn_rows) if r<=state['row']),None)
        if anchor is None:continue
        cells=indexed.get(state['row'],[]);column=''.join(c for c in state['cell'] if c.isalpha())
        # State cell values are from the saved review workbook, including red revisions.
        index=0
        for char in column:index=index*26+ord(char)-64
        value=cells[index-1] if len(cells)>=index else state.get('value','')
        states[anchor].append(dict(field=state['field'],value=value,runs=spans.get(state['cell'],[]),cell=state['cell']))
    turns=[]
    for turn in call['turns']:
        row=turn['row'];cells=indexed.get(row,[]);metric=timing.get(row,{})
        turns.append(dict(row=row,speaker=turn['speaker'],text=cells[2] if len(cells)>2 else turn['text'],runs=spans.get('C'+str(row),[]),
                          states=states[row],start=turn.get('시작 일시',''),end=turn.get('종료 일시',''),seconds=metric.get('seconds'),timing_status=metric.get('status','')))
    feedback=next((r['row'] for r in raw['rows'] if '피드백 항목' in r['cells']),None)
    call_info=next((r['row'] for r in raw['rows'] if any(v.strip()=='통화 정보' for v in r['cells'])),None)
    info=[];notes=[]
    for row in raw['rows']:
        values=row['cells']
        if feedback is not None and row['row']>=feedback:
            if row['row']==feedback:feedback_column=values.index('피드백 항목')
            cells=values[feedback_column:feedback_column+4]
            if any(cells):notes.append(cells)
        elif call_info is not None and call_info<row['row'] and (feedback is None or row['row']<feedback):
            values=[v for v in values if v.strip()]
            if values:info.append(values)
    p=payload or {}
    explanation=failure_reason(p.get('reason',''),call) if p.get('status')=='failed' else concise_bad(p,call)
    return dict(call_id=call['call_id'],payload=p,explanation=explanation,turns=turns,call_info=info,feedback=notes,show_timing=show_timing)

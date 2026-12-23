"""Keep observed text in place and append clearly marked review suggestions."""
def annotate(sheet,call,value):
    from .workbook import Sheet
    turns={t.get('cell','C'+str(t['row'])):t for t in call['turns']}
    states={s['cell']:s for s in call['states']}
    source={**{k:t['text'] for k,t in turns.items()},**{k:s['value'] for k,s in states.items()}}
    notes={};ranges={}
    def note(cell,text):
        if text and text not in notes.setdefault(cell,[]):notes[cell].append(text)
    def strike(cell,part):
        original=source.get(cell,'');start=original.find(part)
        end=start+len(part)
        if part and start<0:
            chars=[];positions=[]
            for index,char in enumerate(original):
                if not char.isspace():
                    folded=char.casefold();chars.extend(folded);positions.extend([index]*len(folded))
            needle=''.join(part.split()).casefold();position=''.join(chars).find(needle)
            if needle and position>=0:start=positions[position];end=positions[position+len(needle)-1]+1
        if part and start>=0:ranges.setdefault(cell,[]).append((start,end))
    detail={d['issue_index']:d for d in value.get('analysis',{}).get('issue_details',[])}
    corrections={}
    for c in value.get('corrections',[]):
        corrections.setdefault(c['cell'],[]).append(c);strike(c['cell'],c['old'])
        note(c['cell'],'[정정값] '+c['new']);note(c['cell'],'[정정 근거] '+c['reason'])
    for index,issue in enumerate(value.get('issues',[])):
        cell=issue['source_cell'];kind=detail.get(index,{}).get('subtype');speaker=turns.get(cell,{}).get('speaker')
        if cell not in corrections and speaker!='고객' and kind!='missing_action' and issue['category'] not in ('action',):strike(cell,issue['as_is'])
        note(cell,'[검수 의견] '+issue['detail']);note(cell,'[기대 동작] '+issue['expected'])
    for alt in value.get('to_be',[]):
        cell='C'+str(alt['row']);turn=turns.get(cell)
        if not turn:continue
        if turn['speaker']=='봇' and alt['utterance'] and alt['utterance']!=turn['text']:
            # If no pinpoint issue was cited, the entire changed bot utterance is the AS-IS difference.
            if cell not in ranges:strike(cell,turn['text'])
            note(cell,'[TO-BE 발화] '+alt['utterance'])
        if alt['action']:
            if turn['speaker']=='액션' and alt['action']!=turn['text'] and turn['text'] not in alt['action']:strike(cell,turn['text'])
            note(cell,'[필요 액션 · 실제 실행 아님] '+alt['action'])
        note(cell,'[올바른 유즈케이스] '+alt['usecase'])
    for cell,items in notes.items():
        if cell not in source:continue
        original=source[cell];pieces=[];spans=sorted(ranges.get(cell,[]));merged=[]
        for start,end in spans:
            if merged and start<=merged[-1][1]:merged[-1]=(merged[-1][0],max(end,merged[-1][1]))
            else:merged.append((start,end))
        cursor=0
        for start,end in merged:pieces.extend([(original[cursor:start],False,None),(original[start:end],True,None)]);cursor=end
        pieces.append((original[cursor:],False,None))
        pieces.append(('\n\n'+'\n'.join(items),False,'FFFF0000'))
        row=int(''.join(c for c in cell if c.isdigit()));sheet.write(row,Sheet.col(cell),'',runs=pieces)

def merge_feedback_input(sheet,row):
    from .workbook import Q
    from lxml import etree as ET
    node=sheet.node.find(Q('mergeCells'))
    if node is None:
        node=ET.Element(Q('mergeCells'))
        later={'phoneticPr','conditionalFormatting','dataValidations','hyperlinks','printOptions','pageMargins','pageSetup','headerFooter','rowBreaks','colBreaks','customProperties','cellWatches','ignoredErrors','smartTags','drawing','legacyDrawing','legacyDrawingHF','picture','oleObjects','controls','webPublishItems','tableParts','extLst'}
        position=next((i for i,n in enumerate(sheet.node) if n.tag.rsplit('}',1)[-1] in later),len(sheet.node));sheet.node.insert(position,node)
    ref=f'D{row}:G{row}'
    if not any(c.get('ref')==ref for c in node):ET.SubElement(node,Q('mergeCell'),ref=ref)
    node.set('count',str(len(node)))

"""Read the supplied settings workbook without installing extra packages."""
import hashlib
import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import ZipFile
import posixpath

NS = {'s': 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}
REL = '{http://schemas.openxmlformats.org/officeDocument/2006/relationships}id'
FILENAME = '환경별설정값관리_하이텔레서비스.xlsx'


def read_workbook(path):
    raw = Path(path).read_bytes()
    return read_workbook_bytes(raw, Path(path).name)


def read_workbook_bytes(raw, source_name=FILENAME):
    import io
    with ZipFile(io.BytesIO(raw)) as archive:
        strings = []
        if 'xl/sharedStrings.xml' in archive.namelist():
            strings = [''.join(si.itertext()) for si in ET.fromstring(archive.read('xl/sharedStrings.xml'))]
        workbook = ET.fromstring(archive.read('xl/workbook.xml'))
        rels = {r.attrib['Id']: r.attrib['Target'] for r in ET.fromstring(archive.read('xl/_rels/workbook.xml.rels'))}
        result = {}
        for sheet in workbook.find('s:sheets', NS):
            target = rels[sheet.attrib[REL]]
            target = target.lstrip('/') if target.startswith('/') else posixpath.normpath('xl/' + target)
            xml = ET.fromstring(archive.read(target))
            rows = []
            for row in xml.findall('s:sheetData/s:row', NS):
                values = {}
                for cell in row.findall('s:c', NS):
                    address = cell.attrib['r']
                    col = re.match(r'[A-Z]+', address).group()
                    node = cell.find('s:v', NS)
                    value = node.text if node is not None else None
                    kind = cell.attrib.get('t')
                    if kind == 'inlineStr':
                        value = ''.join(n.text or '' for n in cell.findall('.//s:t', NS))
                    elif kind == 's' and value is not None:
                        value = strings[int(value)]
                    elif value is not None and kind not in ('str', 'e', 'd'):
                        numeric = float(value)
                        value = int(numeric) if numeric.is_integer() else numeric
                    values[col] = value
                if values:
                    rows.append((int(row.attrib['r']), values))
            result[sheet.attrib['name']] = rows
        history = result.get('설정 변경 History')
        if not history:
            raise ValueError('설정 변경 History 시트를 찾을 수 없습니다.')
        records = []
        epoch1904 = workbook.find('s:workbookPr', NS)
        epoch = datetime(1904, 1, 1) if epoch1904 is not None and epoch1904.attrib.get('date1904') in ('1', 'true') else datetime(1899, 12, 30)
        for rownum, values in history:
            if rownum < 3 or values.get('A') is None:
                continue
            if values.get('C') not in ('검수기', '상용기'):
                raise ValueError(f'{rownum}행의 환경을 확인해 주세요.')
            record = {chr(65 + i): values.get(chr(65 + i)) for i in range(24)}
            if isinstance(record['B'], (int, float)):
                record['B'] = (epoch + timedelta(milliseconds=round(record['B'] * 86400000))).isoformat(timespec='seconds')
            record['_row'] = rownum
            records.append(record)
        if not records:
            raise ValueError('표시할 설정 이력이 없습니다.')
        definitions = [v for n, v in result.get('설정 항목 정의', []) if n > 1]
        return {'source': source_name, 'revision': hashlib.sha256(raw).hexdigest(), 'records': records, 'definitions': definitions}


def load_data(source):
    return read_workbook(source)


if __name__ == '__main__':
    import argparse
    parser = argparse.ArgumentParser(description='Refresh the embedded Excel snapshot in index.html')
    parser.add_argument('--workbook', type=Path, default=Path(__file__).resolve().parent.parent / FILENAME)
    args = parser.parse_args()
    data = load_data(args.workbook)
    root = Path(__file__).resolve().parent
    page = root / 'index.html'
    text = page.read_text(encoding='utf-8')
    payload = json.dumps(data, ensure_ascii=False).replace('<', '\\u003c')
    text, count = re.subn(r'(?<=<script id="initial-data" type="application/json">).*?(?=</script>)', lambda _: payload, text, count=1, flags=re.S)
    if count != 1:
        raise ValueError('HTML 데이터 영역을 찾을 수 없습니다.')
    page.write_text(text, encoding='utf-8')
    print(f'Updated {len(data["records"])} records: {page}')

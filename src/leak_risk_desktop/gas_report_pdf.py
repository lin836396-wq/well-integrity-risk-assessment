"""Local electronic-report reader. No calculation properties or model inputs are changed.

Recognition uses section headings, numbered table rows and explicit units, never
page numbers or absolute coordinates. Unrecognised rows fail closed.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from decimal import Decimal, InvalidOperation
from pathlib import Path
import hashlib
import math
import re
import unicodedata

from modules.module1_basic_data.gas_composition import PROPERTY_LIBRARY


SCAN_MESSAGE = '该文件为扫描版PDF，当前版本无法可靠自动读取，请使用电子版报告或人工录入。'
COMP_TITLE = '天然气组成检测结果'
PHYS_TITLE = '天然气物性参数结果'
H2S_TITLE = '硫化氢检测结果'


def compact(value):
    return re.sub(r'\s+', '', unicodedata.normalize('NFKC', value)).replace('−', '-').replace('—', '-')


def station_key(value):
    # Exact normalised identifier, never substring/fuzzy matching.
    return compact(value).replace('井', '').casefold()


def component_code(name):
    key = compact(name).strip(',;:')
    names = {compact(p.name_zh): p.code for p in PROPERTY_LIBRARY}
    # Report terminology aliases point only to the existing component catalogue.
    names.update({'氦气': 'He', '氢气': 'H2', '氮气': 'N2', '氧气': 'O2',
                  '己烷及更重组分': 'C6+', '己烷及以上组分': 'C6+'})
    return names.get(key)


@dataclass
class ComponentResult:
    name: str
    raw: str
    code: str | None
    value: float | None
    not_detected: bool
    detection_limit_percent: float | None
    unit: str


@dataclass
class GasReport:
    filename: str = ''
    sha256: str = ''
    metadata: dict = field(default_factory=dict)
    components: list[ComponentResult] = field(default_factory=list)
    properties: dict = field(default_factory=dict)
    errors: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    h2s_check: str = '未取得独立硫化氢结果，无法交叉核对'

    @property
    def detected_total(self):
        return sum((Decimal(str(r.value)) for r in self.components if r.value is not None), Decimal(0))

    @property
    def nondetect_count(self):
        return sum(r.not_detected for r in self.components)

    @property
    def unsupported_nondetect(self):
        return [r.name for r in self.components if r.code is None and r.not_detected]

    def values(self, *, confirm_nondetect=False, confirm_unsupported=False):
        if self.errors:
            raise ValueError('；'.join(self.errors))
        if self.nondetect_count and not confirm_nondetect:
            raise ValueError('请确认未检出不等于实测为零，本次计算按0采用。')
        if self.unsupported_nondetect and not confirm_unsupported:
            raise ValueError('请确认不支持的未检出项目仅保留原文、不填入其他组分：'+'、'.join(self.unsupported_nondetect))
        return {r.code: (0.0 if r.not_detected else r.value) for r in self.components if r.code is not None}

    def evidence(self):
        return asdict(self)


def read_report(path):
    """Read bytes once; the report itself is never written or uploaded."""
    from pypdf import PdfReader
    from io import BytesIO
    path = Path(path)
    try:
        data = path.read_bytes()
        if len(data) > 50 * 1024 * 1024:
            raise ValueError('PDF超过50 MB，请选择单份电子版气质报告。')
        reader = PdfReader(BytesIO(data))
        if reader.is_encrypted:
            raise ValueError('PDF受密码保护，请提供未加密的电子版报告。')
        if len(reader.pages) > 100:
            raise ValueError('PDF超过100页，请选择单份气质报告。')
        pages = [p.extract_text() or '' for p in reader.pages]
    except ValueError:
        raise
    except Exception as exc:
        raise ValueError('PDF读取失败，文件可能损坏或无法解码：'+str(exc)) from exc
    if not ''.join(pages).strip():
        raise ValueError(SCAN_MESSAGE)
    report = parse_pages(pages)
    report.filename = path.name
    report.sha256 = hashlib.sha256(data).hexdigest()
    return report


def parse_pages(pages):
    report = GasReport()
    text = '\n'.join(pages)
    flat = compact(text)
    def capture(pattern):
        match = re.search(pattern, flat)
        return match.group(1) if match else None
    meta = report.metadata
    meta['报告编号'] = capture(r'(?:No[.:]?|№[:：]?|报告编号[:：]?)([A-Za-z]+\d+)')
    meta['样品名称'] = capture(r'样品名称[:：]?(.*?)(?:委托单位|检验类别)')
    meta['井站或井号'] = None
    if meta['样品名称']:
        well = re.search(r'\(([^()]+?井)', meta['样品名称'])
        if well:
            meta['井站或井号'] = well.group(1)
    meta['取样位置'] = capture(r'(?:取样地点|取样位置)[:：]?(.*?)(?:样品数量|取样日期|原编号)')
    meta['取样日期'] = capture(r'取样日期[:：]?(\d{4}[-年]\d{1,2}[-月]\d{1,2}日?)')
    meta['检验日期'] = capture(r'检验日期[:：]?(\d{4}[-年]\d{1,2}[-月]\d{1,2}日?(?:至\d{4}[-年]\d{1,2}[-月]\d{1,2}日?)?)')
    meta['样品编号'] = capture(r'样品编号[:：]?([A-Za-z]+\d+)')
    units = [compact(line) for line in text.splitlines() if re.fullmatch(r'.*(?:检验|检测).*?(?:有限公司|中心|研究院)', compact(line))]
    meta['检测单位'] = units[0] if units else None
    limit = capture(r'天然气组成检出限[:：]?([\d.]+)%')
    meta['检出限（%）'] = float(limit) if limit else None
    ref = re.search(r'(?:参比条件为[:：]?|\()([\d.]+)kPa[,，]([+-]?[\d.]+)°?C', flat)
    meta['参比压力（kPa）'] = float(ref[1]) if ref else None
    meta['参比温度（℃）'] = float(ref[2]) if ref else None
    if '检测项目' not in flat or '检测结果' not in flat:
        report.errors.append('缺少“检测项目”或“检测结果”表头，无法可靠识别表格。')
    if COMP_TITLE not in flat:
        report.errors.append('无法识别“天然气组成检测结果”表格。')
        return report
    # Remove only recognised page furniture. Preserve every numbered result row,
    # including unknown components, and preserve row fragments across pages.
    chunks = {COMP_TITLE: [], PHYS_TITLE: [], H2S_TITLE: []}
    section = None
    for page in pages:
        for line in page.splitlines():
            line = line.strip()
            key = compact(line)
            if key in chunks:
                section = key
                continue
            if not line or section is None:
                continue
            if (key.startswith(('#', '№', 'No:')) or '检测项目' in key or key == '检测报告'
                or re.search(r'共\d+页|第\d+页|以下空白', key)
                or key.endswith(('有限公司', '检测中心'))
                or key.startswith(('批准:', '审核:', '主检:', '签发日期:'))):
                continue
            chunks[section].append(line)
    def rows(section):
        body = '\n'.join(chunks[section])
        matches = list(re.finditer(r'(?m)^\s*(\d+)\s+(?=[^\d\s])', body))
        if not matches and body:
            report.errors.append('无法识别'+section+'的序号行，请人工核对。')
        for index, match in enumerate(matches):
            end = matches[index+1].start() if index+1 < len(matches) else len(body)
            yield body[match.end():end].strip()
    seen = {}
    for row in rows(COMP_TITLE):
        # Standard references are not results and may themselves contain digits.
        raw = re.split(r'\b(?:GB|SY|ISO|ASTM|DB)\s*[/／T-]', row, maxsplit=1)[0]
        normal = compact(raw)
        match = re.fullmatch(r'(.+?)[,;]?\(([^()]+)\)%[,;]?(.+)', normal)
        if not match:
            report.errors.append('组分行缺少可确认的单位或结果：'+normal)
            continue
        name, unit, result = match.groups()
        name = name.rstrip(',;')
        unit = '('+unit+')%'
        if unit != '(mol/mol)%':
            report.errors.append(name+'单位为'+unit+'，本轮仅支持(mol/mol)%。')
        nd = result == '未检出'
        value = None
        if not nd:
            try:
                number = Decimal(result)
                if not number.is_finite() or number < 0 or number > 100:
                    raise InvalidOperation()
                value = float(number)
            except InvalidOperation:
                report.errors.append(name+'检测结果无法可靠读取：'+result)
        code = component_code(name)
        item = ComponentResult(name, result, code, value, nd, meta['检出限（%）'], unit)
        key = code or name
        if key in seen:
            report.errors.append('同一组分重复出现'+('且结果冲突' if seen[key].raw != result else '')+'：'+name)
        else:
            seen[key] = item
            report.components.append(item)
        if code is None:
            if nd:
                report.warnings.append(name+'不在现有组分目录；仅允许明确确认后保留“未检出”原文并略过数值填入，不合并到其他组分。')
            else:
                report.errors.append('软件不支持该组分，禁止填入：'+name)
        if nd and meta['检出限（%）'] is None:
            report.errors.append(name+'未检出，但未识别到天然气组成检出限。')
    if not report.components:
        report.errors.append('天然气组成表中未识别到有效组分。')
    if abs(report.detected_total - Decimal(100)) > Decimal('0.00000001'):
        report.errors.append(f'已检出组分合计{report.detected_total}%（未检出取0），不是100%；请核对原报告，本次不自动归一化。')
    meta['组分单位'] = '(mol/mol)%' if report.components and all(r.unit == '(mol/mol)%' for r in report.components) else None
    prop_names = ('相对密度', '密度', '高位发热量', '低位发热量', '沃泊指数', '压缩因子', '硫化氢质量浓度', '硫化氢体积分数')
    for section in (PHYS_TITLE, H2S_TITLE):
        for row in rows(section):
            normal = compact(re.split(r'\b(?:GB|SY|ISO|ASTM|DB)\s*[/／T-]', row, maxsplit=1)[0])
            name = next((n for n in prop_names if normal.startswith(n)), None)
            if not name:
                report.warnings.append('未识别的辅助结果，仅供人工核对：'+normal)
                continue
            rest = re.sub(r'\([^()]*\)', '', normal[len(name):]).lstrip(',;')
            units = {'密度': 'kg/m3', '相对密度': '', '高位发热量': 'MJ/m3', '低位发热量': 'MJ/m3',
                     '沃泊指数': 'MJ/m3', '压缩因子': '', '硫化氢质量浓度': 'mg/m3', '硫化氢体积分数': '%'}
            unit = units[name]
            if unit and not rest.startswith(unit):
                report.errors.append(name+'缺少明确单位，请核对。')
                continue
            result = rest[len(unit):].strip(',;')
            # NFKC converts superscript 3 into 3: x10³ becomes x103.
            num = re.fullmatch(r'([\d.]+)(?:[×xX]10\^?([+-]?\d+))?', result)
            if not num:
                report.errors.append(name+'结果无法可靠读取：'+result)
                continue
            try:
                exponent = int(num[2]) if num[2] else 0
                if abs(exponent) > 100:
                    raise ValueError('指数超出可读取范围')
                value = float(num[1]) * 10**exponent
                if not math.isfinite(value):
                    raise ValueError('非有限数值')
            except (ValueError, OverflowError):
                report.errors.append(name+'结果无法可靠读取：'+result)
                continue
            if name in report.properties and report.properties[name]['value'] != value:
                report.errors.append(name+'出现冲突值。')
            displayed = num[1]+'×10^'+num[2] if num[2] else result
            report.properties[name] = dict(raw=displayed, source_text=row, value=value, unit=unit.replace('m3', 'm³'))
    h2s = seen.get('H2S')
    independent = report.properties.get('硫化氢体积分数')
    if h2s and independent:
        if h2s.value is not None and Decimal(str(h2s.value)) == Decimal(str(independent['value'])):
            report.h2s_check = '核对一致'
        else:
            report.h2s_check = '不一致，禁止确认填入'
            report.errors.append('组成表与独立硫化氢体积分数不一致，请核对报告；质量浓度不参与组分合计。')
    if not independent:
        report.warnings.append(report.h2s_check)
    return report

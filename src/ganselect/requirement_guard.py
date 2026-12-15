"""模型需求的有限原文校验；只检查明确表达，不能推断或修补用户条件。"""
import re
from dataclasses import dataclass
from decimal import Decimal

from ganselect.units import convert
from ganselect.schemas import voltage_basis_from_text


NUMBER = r'[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[eE][+-]?\d+)?'
QUANTITY = re.compile(rf'(?<![A-Za-z0-9_.])({NUMBER})\s*(mOhm|mohm|ohm|mΩ|Ω|kV|V|mA|A|MHz|kHz|Hz|°C|℃|degC|K/W|K|nC|pC|uC|µC|C|%)(?![A-Za-z0-9_])')
RDS = r'(?:RDS\s*\(?\s*on\s*\)?|导通电阻|电阻)'
CHARGE_NAMES = {'qg':r'(?<![A-Za-z0-9_])Q_?G(?![A-Za-z0-9_])|(?:总)?栅(?:极)?电荷|(?:total\s+)?gate\s+charge',
                'qoss':r'(?<![A-Za-z0-9_])Q_?OSS(?![A-Za-z0-9_])|输出电荷|output\s+charge'}
HARD = r'必须|只接受|只能|务必|要求|不超过|不低于|至少|不得|小于|大于|超过|[<>≤≥]'
SOFT = r'最好|优先|尽量|希望|偏低'
TARGETS = {'device_vds_rating_min_v':'V', 'rated_id':'A', 'actual_current_a':'A',
           'rds_on':'ohm', 'voltage_fraction':'dimensionless', 'tj_min':'degC', 'tj_max':'degC',
           'bus_voltage_v':'V', 'max_repetitive_voltage_v':'V', 'switching_frequency_hz':'Hz'}
CONDITION_FIELDS = {'tj':('tj_deg_c','degC'), 'tc':('tc_deg_c','degC'), 'ta':('ta_deg_c','degC'),
                    'vgs':('vgs_v','V'), 'vds':('vds_v','V'), 'vdd':('vdd_v','V'), 'ig':('ig_a','A'), 'id':('id_a','A')}
COOLING = {'顶面':'top_side', '底面':'bottom_side', '双面':'dual_side',
           'top-side':'top_side', 'top_side':'top_side', 'bottom-side':'bottom_side', 'bottom_side':'bottom_side'}


class RequirementSourceError(ValueError):
    def __init__(self, code, field, span):
        self.issues = [{'code':code, 'field':field, 'source_span':span}]
        super().__init__('requirement_source:' + code + ':' + field)


@dataclass(frozen=True)
class SourceValue:
    field: str
    value: Decimal | str
    span: str
    statement: str
    soft: bool = False
    condition_source: str | None = None


def _fail(code, field, span):
    raise RequirementSourceError(code, field, span)


def _quantities(text):
    for match in QUANTITY.finditer(text):
        value, unit = match[1],match[2]
        yield match, value, {'℃':'degC', '%':'percent', 'mohm':'milliohm'}.get(unit,unit)


def _conditions(text):
    values = {}
    spans = []
    # 只接收明确起止语法；扫描终点不是单点VGS/VDS，VDD也不改称VDS。
    sweep = rf'(?<![A-Za-z0-9_])(VGS|VDS)\s*(?:=|从)\s*({NUMBER})\s*(kV|V)?\s*(?:to|至|到|\.{{2,3}}|…|～|~|→|-)\s*({NUMBER})\s*(kV|V)(?![A-Za-z0-9_])'
    for match in re.finditer(sweep,text,re.I):
        for suffix,number,unit in [('start',match[2],match[3] or match[5]), ('end',match[4],match[5])]:
            field = match[1].lower()+'_'+suffix+'_v'
            normalized = convert(number,'kV' if unit.lower() == 'kv' else 'V','V')
            if field in values and values[field] != normalized:
                _fail('ambiguous_conditions',field,text)
            values[field] = normalized
        spans.append((match.start(),match.end()))
    for match, value, unit in _quantities(text):
        if any(start <= match.start() < end for start,end in spans):
            continue
        label = re.search(r'(?<![A-Za-z0-9_])(Tj|Tc|Ta|VGS|VDS|VDD|IG|ID)\s*=\s*$',text[:match.start()],re.I)
        if label:
            field,target = CONDITION_FIELDS[label[1].lower()]
            normalized = convert(value,unit,target)
            if field in values and values[field] != normalized:
                _fail('ambiguous_conditions',field,text)
            values[field] = normalized
            spans.append((label.start(),match.end()))
    # 明确赋值不能因语法未支持而消失；单点前缀也不能吞掉后续范围。
    labels = r'(?<![A-Za-z0-9_])(Tj|Tc|Ta|VGS|VDS|VDD|IG|ID)\s*(?:=|从)'
    for label in re.finditer(labels,text,re.I):
        covered = next(((start,end) for start,end in spans if start <= label.start() < end),None)
        if covered is None or re.match(r'\s*(?:[-–—/~～→…=]|\.{2}|to\b|至|到)',text[covered[1]:],re.I):
            _fail('unsupported_condition_syntax',CONDITION_FIELDS[label[1].lower()][0],text)
    return values,spans


def _value_type(text, parameter_pattern=RDS):
    typ = bool(re.search(r'典型|\btyp(?:ical)?\b',text,re.I))
    # 裸“最大”须紧邻电阻名；不能借用最大额定电流或最大重复电压。
    maximum = bool(re.search(rf'最大值|\bmax(?:imum)?\b|最大\s*(?:{parameter_pattern})|'
                            rf'(?:{parameter_pattern})\s*最大(?=\s*(?:值|是|为|必须|不超过|不大于|[<≤=，,；;。!?！？]|\d|$))',text,re.I))
    if typ and maximum:
        _fail('ambiguous_value_type','rds_on',text)
    return 'typ' if typ else ('max' if maximum else None)


def _scan(statement):
    """条件赋值先剥离，再按参数锚点归属量值；型号中的数字不是量值。"""
    _,condition_spans = _conditions(statement)
    text = list(statement)
    for start,end in condition_spans:
        text[start:end] = ' ' * (end-start)
    text = ''.join(text)
    values = []
    cursor = scope_start = 0
    for clause in re.split(r'[，,、；;。]|并且|而且|以及|同时|且',text):
        clause_start = text.find(clause,cursor)
        cursor = clause_start + len(clause)
        found_quantity = False
        soft = bool(re.search(SOFT,clause))
        if re.search(r'(?:顶面|底面|双面).*(?:或|或者).*(?:顶面|底面|双面)',clause):
            _fail('unsupported_alternative','cooling_type',statement)
        for name,value in COOLING.items():
            if name in clause:
                if re.search(r'不是|不要|非顶|非底',clause):
                    _fail('unsupported_negation','cooling_type',statement)
                values.append(SourceValue('cooling_type',value,clause,statement,soft))
                break
        for match,number,unit in _quantities(clause):
            field = None
            if unit in {'V','kV'}:
                if '母线' in clause:
                    field = 'bus_voltage_v'
                elif re.search(r'最大重复|重复.*应力',clause):
                    field = 'max_repetitive_voltage_v'
                elif re.search(r'耐压|等级|电压类别|voltage\s+class|击穿|breakdown|器件|GaN|SiC|MOSFET|选|VDS',clause,re.I) and not re.search(r'瞬态|脉冲',clause):
                    field = 'device_vds_rating_min_v'
            elif unit in {'A','mA'}:
                if '额定' in clause:
                    field = 'rated_id'
                elif re.search(r'实际|承载|工作电流|负载电流',clause):
                    field = 'actual_current_a'
            elif unit in {'Ω','mΩ','mOhm','milliohm','ohm'} and re.search(RDS,clause,re.I) and not re.search(r'栅极电阻|栅电阻',clause):
                field = 'rds_on'
            elif unit in {'Hz','kHz','MHz'}:
                field = 'switching_frequency_hz'
            elif unit == 'percent' and re.search(r'额定|比例',clause):
                field = 'voltage_fraction'
            elif unit in {'degC','°C','K'} and '结温' in clause:
                field = 'tj_min' if re.search(r'下限|最低',clause) else ('tj_max' if re.search(r'上限|最高',clause) else None)
            if field:
                # 当前契约只有非严格阈值；不将 < 或 > 静默变成 <= 或 >=。
                if re.search(r'(?<!不)小于|(?<!不)低于|(?<!不)超过|(?<!不)大于|(?<![<>=])[<>](?!=)',clause):
                    _fail('unsupported_strict_operator',field,statement)
                expected_operator = {'device_vds_rating_min_v':'>=', 'rated_id':'>=', 'actual_current_a':'>=',
                                     'rds_on':'<=', 'voltage_fraction':'<='}.get(field)
                operator = next((op for pattern,op in [(r'不超过|不大于|至多|<=|≤','<='),
                    (r'至少|不低于|不少于|>=|≥','>='),(r'等于|==','==')] if re.search(pattern,clause)),None)
                if expected_operator and operator and operator != expected_operator:
                    _fail('unsupported_operator',field,statement)
                condition_source = None
                if field == 'device_vds_rating_min_v':
                    # 前置条件属于紧随其后的参数；后续RDS/电流/另一电压条款有自己的条件。
                    condition_source = statement[scope_start:cursor]
                    if not re.search(RDS+r'|额定.*电流|耐压|电压|等级|击穿|breakdown',text[cursor:],re.I):
                        condition_source += statement[cursor:]
                values.append(SourceValue(field,convert(number,unit,TARGETS[field]),clause,statement,soft,condition_source))
                found_quantity = True
            elif re.search(HARD,clause):
                _fail('unmapped_quantity','unknown',statement)
        if found_quantity:
            scope_start = cursor
    return values


def _source_key(value):
    if value.field != 'device_vds_rating_min_v':
        return value.field,None
    try:
        return value.field,voltage_basis_from_text(value.span) or 'continuous_rating'
    except ValueError:
        _fail('ambiguous_voltage_basis',value.field,value.statement)


def _active_values(raw_text):
    """只在明确修改/取消时移除同字段旧条件；普通后续输入不能吞掉旧约束。"""
    active = []
    statements = re.split(r'[；;。\n!?！？]',raw_text)
    for statement in statements:
        if not statement.strip():
            continue
        statement = re.sub(r'^第\d+轮用户输入：','',statement)
        modifying = bool(re.search(r'修改|改为|改成|调整为',statement))
        if '散热面不限' in statement:
            active = [v for v in active if v.field != 'cooling_type']
            statement = statement.replace('散热面不限','')
        cancel_pattern = r'取消(?:之前的|原有的)?(必须)?(顶面|底面|双面)散热(偏好|硬约束|要求|限制)?'
        for cancellation in re.finditer(cancel_pattern,statement):
            value = COOLING[cancellation[2]]
            soft = True if cancellation[3] == '偏好' else (False if cancellation[1] or cancellation[3] else None)
            targets = [v for v in active if v.field == 'cooling_type' and v.value == value and (soft is None or v.soft == soft)]
            if len({v.soft for v in targets}) > 1:
                _fail('ambiguous_cancellation','cooling_type',statement)
            active = [v for v in active if v not in targets]
        # 只删除取消短语，不能吞掉“并且将耐压改为700V”等连接条件。
        statement = re.sub(cancel_pattern,'',statement)
        statement = re.sub(r'^修改要求[:：]?','',statement)
        found = _scan(statement)
        if modifying:
            fields = {_source_key(v) for v in found}
            active = [v for v in active if _source_key(v) not in fields]
        # 显式硬条款必须有可检查的字段；连接词后的条款继承“必须”。
        hard_scope = False
        for clause in re.split(r'([，,、]|并且|而且|以及|同时|且)',statement):
            if clause in {'，',',','、'}:
                hard_scope = False
                continue
            if clause in {'并且','而且','以及','同时','且'}:
                continue
            hard_scope = hard_scope or bool(re.search(HARD,clause))
            if not hard_scope or not clause.strip():
                continue
            if _scan(clause):
                continue
            if _conditions(clause)[0] or re.search(r'^(要求)?在\s*$',clause.strip()):
                continue
            if re.search(r'其余.*不变|不能用瞬态或脉冲耐压代替',clause):
                continue
            if re.fullmatch(r'\s*(?:必须|只接受|只能|要求|务必)(?:使用|选择|采用|是|为)?\s*(?:GaN|SiC|氮化镓|碳化硅)\s*(?:MOSFET|器件)?\s*',clause,re.I):
                continue  # 家族义务由corpus_scope绑定；不能吞掉同条中的其他要求。
            if re.search(r'封装',clause):
                found.append(SourceValue('package_code','',clause,statement))
            else:
                _fail('unsupported_hard_clause','unknown',clause)
        active.extend(found)
    return active


def _check_conditions(actual, text):
    expected,_ = _conditions(text)
    supplied = {key:Decimal(str(value)) if isinstance(value,(int,float)) else value for key,value in actual.items() if value is not None}
    if supplied != expected:
        _fail('condition_mismatch','conditions',text)


def _matches(constraint, value):
    if constraint.field != value.field or value.soft:
        return False
    if value.field == 'package_code':
        return constraint.value in value.span
    number = constraint.value if value.field == 'cooling_type' else convert(constraint.value,constraint.unit,TARGETS[value.field])
    if number != value.value:
        return False
    if value.field == 'device_vds_rating_min_v':
        basis = _source_key(value)[1]
        expected,_ = _conditions(value.condition_source)
        supplied = {key:Decimal(str(item)) if isinstance(item,(int,float)) else item for key,item in constraint.conditions.items() if item is not None}
        return constraint.voltage_basis == basis and supplied == expected
    if value.field in {'rds_on','rated_id'}:
        expected,_ = _conditions(value.statement)
        supplied = {key:Decimal(str(item)) if isinstance(item,(int,float)) else item for key,item in constraint.conditions.items() if item is not None}
        return supplied == expected and (value.field != 'rds_on' or constraint.value_type == _value_type(value.statement))
    return True


def validate_requirement_source(request):
    from ganselect.corpus_scope import resolve_scope
    if resolve_scope(request.raw_text,request.corpus_scope) != request.corpus_scope:
        _fail('corpus_scope_mismatch','corpus_scope',request.raw_text)
    values = _active_values(request.raw_text)
    constraints = request.hard_constraints
    for constraint in constraints:
        matching = [v for v in values if v.field == constraint.field and not v.soft]
        if constraint.field == 'package_code':
            matching = [v for v in matching if constraint.value in v.span and v.span.strip() in constraint.source_span]
        else:
            number = constraint.value if constraint.field == 'cooling_type' else convert(constraint.value,constraint.unit,TARGETS[constraint.field])
            matching = [v for v in matching if v.value == number]
            # 必须在所引片段内有同参数的量值/散热语义，不能用裸数字或其他字段背书。
            # “至少650 V”等短片段须由仍有效的完整参数条款提供锚点，裸数字不够。
            abbreviated = re.fullmatch(rf'\s*(至少|不低于|不超过|>=|<=|≤|≥)\s*{NUMBER}\s*(kV|V|mA|A|mΩ|Ω|mOhm|ohm)\s*',constraint.source_span)
            local = [v for v in matching if constraint.source_span in v.statement] if abbreviated else _scan(constraint.source_span)
            if not any(v.field == constraint.field and v.value == number and not v.soft for v in local):
                matching = []
        if not matching or not any(_matches(constraint,value) for value in matching):
            _fail('constraint_mismatch',constraint.field,constraint.source_span)
        if constraint.field not in {'rds_on','rated_id','device_vds_rating_min_v'} and any(value is not None for value in constraint.conditions.values()):
            _check_conditions(constraint.conditions,constraint.source_span)
    context = request.operating_context
    context_fields = {'bus_voltage_v','max_repetitive_voltage_v','switching_frequency_hz'}
    for field in context_fields:
        expected = {v.value for v in values if v.field == field}
        supplied = getattr(context,field)
        if expected != (set() if supplied is None else {Decimal(str(supplied))}):
            _fail('context_mismatch',field,request.raw_text)
    actual_values = {v.value for v in values if v.field == 'actual_current_a'}
    if context.actual_current_a is not None and Decimal(str(context.actual_current_a)) not in actual_values:
        _fail('context_mismatch','actual_current_a',request.raw_text)
    if context.current_kind is not None and not re.search({'rms':r'RMS|有效值','average':r'平均','peak':r'峰值'}[context.current_kind],request.raw_text,re.I):
        _fail('invented_current_kind','current_kind',request.raw_text)
    for value in values:
        if value.field in context_fields:
            continue
        if value.soft:
            if value.field == 'cooling_type' and value.value == 'top_side' and 'top_side' in request.soft_preferences:
                continue
            _fail('unsupported_or_omitted_preference',value.field,value.statement)
        if not any(_matches(c,value) for c in constraints):
            _fail('omitted_constraint',value.field,value.statement)
    if 'top_side' in request.soft_preferences and not any(v.field == 'cooling_type' and v.value == 'top_side' and v.soft for v in values):
        _fail('invented_preference','cooling_type',request.raw_text)
    return [{'field':v.field,'source_span':v.statement,'status':'checked'} for v in values]


def validate_fact_source(question):
    # 事实问答不是绕过选型检查的另一条通道。
    raw = question.raw_text
    if re.search(r'母线|选型|选.*(?:GaN|SiC|MOSFET|器件|耐压)|必须|只接受|连续耐压.*至少|至少.*等级',raw,re.I):
        _fail('selection_as_fact','request_kind',raw)
    _check_conditions(question.conditions,raw)
    charge_names = {name for name,pattern in CHARGE_NAMES.items() if re.search(pattern,raw,re.I)}
    if charge_names or question.parameter_name in CHARGE_NAMES:
        pattern = CHARGE_NAMES.get(question.parameter_name)
        if (charge_names != {question.parameter_name} or pattern is None
                or not re.search(pattern,question.parameter_source_span,re.I)
                or question.value_type != _value_type(raw,pattern)):
            _fail('fact_parameter_mismatch','parameter_name',question.parameter_source_span)
    if question.parameter_name == 'rds_on':
        if not re.search(RDS,question.parameter_source_span,re.I) or question.value_type != _value_type(raw):
            _fail('fact_parameter_mismatch','parameter_name',question.parameter_source_span)
    if question.parameter_name == 'vgs':
        if not re.search(r'栅源电压|驱动电压|VGS|gate.drive.voltage', question.parameter_source_span, re.I):
            _fail('fact_parameter_mismatch','parameter_name',question.parameter_source_span)
        if re.search(r'推荐|建议|recommended', raw, re.I) and question.rating_kind != 'recommended':
            _fail('fact_parameter_mismatch','rating_kind',question.parameter_source_span)
    if question.parameter_name == 'vds_blocking' and not re.search(r'阻断|blocking', question.parameter_source_span, re.I):
        _fail('fact_parameter_mismatch','parameter_name',question.parameter_source_span)
    if question.parameter_name in {'voltage_class','vds_breakdown'}:
        pattern = r'等级|类别|voltage\s+class' if question.parameter_name == 'voltage_class' else r'击穿|breakdown|VDSS'
        if question.parameter_name == 'vds_breakdown' and question.device_id.startswith('GNP'):
            pattern = r'击穿|breakdown|V\(BR\)DSS'
        expected_type = 'nominal' if question.parameter_name == 'voltage_class' else 'min'
        if not re.search(pattern,question.parameter_source_span,re.I) or question.value_type not in {None,expected_type} or question.rating_kind not in {None,'not_applicable'}:
            _fail('fact_parameter_mismatch','parameter_name',question.parameter_source_span)
    elif question.parameter_name == 'vds' and re.search(r'击穿|breakdown|电压等级',question.parameter_source_span,re.I):
        _fail('fact_parameter_mismatch','parameter_name',question.parameter_source_span)
    from ganselect.units import PARAMETER_UNITS
    target = PARAMETER_UNITS[question.parameter_name]
    operators = [(r'不超过|不大于|<=|≤','<='),(r'至少|不低于|>=|≥','>='),
                 (r'超过|大于|>','>'),(r'小于|低于|<','<'),(r'等于|==','==')]
    # 从完整问题反查声称/比较义务，不能信任模型用短span隐藏另一组量值。
    expected = {'claimed':[], 'threshold':[]}
    _,condition_spans = _conditions(raw)
    for match,number,unit in _quantities(raw):
        if any(start <= match.start() < end for start,end in condition_spans):
            continue
        try:
            normalized = convert(number,unit,target)
        except ValueError:
            continue
        prefix = raw[:match.start()].rstrip()
        operator = next((op for pattern,op in operators if re.search('(?:'+pattern+r')\s*$',prefix)),None)
        expected['threshold' if operator else 'claimed'].append((normalized,operator))
    for prefix in ('claimed','threshold'):
        value = getattr(question,prefix+'_value')
        actual = [] if value is None else [(convert(value,getattr(question,prefix+'_unit'),target),
                                            question.comparison_operator if prefix == 'threshold' else None)]
        if actual != expected[prefix]:
            _fail('fact_role_or_coverage_mismatch',prefix,raw)
        if value is None:
            continue
        span = getattr(question,prefix+'_source_span')
        numbers = []
        for _,number,unit in _quantities(span):
            try:
                numbers.append(convert(number,unit,PARAMETER_UNITS[question.parameter_name]))
            except ValueError:
                continue
        if numbers != [convert(value,getattr(question,prefix+'_unit'),PARAMETER_UNITS[question.parameter_name])]:
            _fail('fact_value_mismatch',prefix,span)
    if question.threshold_value is not None:
        span = question.threshold_source_span
        found = next((operator for pattern,operator in operators if re.search(pattern,span)),None)
        if found != question.comparison_operator:
            _fail('fact_operator_mismatch','comparison_operator',span)
    return []

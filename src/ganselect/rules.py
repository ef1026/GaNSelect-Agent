"""Gate 0–3：额定值边界与硬约束，未知工况不会自动匹配。"""
from decimal import Decimal

from ganselect.schemas import Constraint, Device, GateResult, Requirement
from ganselect.units import convert, temperature


def gate_zero(request: Requirement) -> list[str]:
    questions = []
    context = request.operating_context
    if context.bus_voltage_v is None and not any(c.field == 'device_vds_rating_min_v' for c in request.hard_constraints):
        questions.append('请提供母线电压或器件电压要求，并区分产品等级、连续额定值与击穿下限。')
    if not request.hard_constraints and not context.application and not request.soft_preferences and context.bus_voltage_v is None:
        questions.append('请说明选型用途或目标。')
    for c in request.hard_constraints:
        if c.field == 'device_vds_rating_min_v' and c.voltage_basis == 'breakdown_minimum' and any(c.conditions.get(key) is None for key in ('tj_deg_c', 'vgs_v', 'id_a')):
            questions.append(f'{c.constraint_id}：请明确击穿下限的 Tj、VGS 和 ID 测试条件。')
        if c.field == 'rds_on' and (c.value_type not in {'typ', 'max'} or c.conditions.get('tj_deg_c') is None or c.conditions.get('id_a') is None or (c.conditions.get('vgs_v') is None and c.conditions.get('ig_a') is None)):
            questions.append(f'{c.constraint_id}：请明确电阻值类型、结温、漏极电流及栅极电压或电流条件。')
        if c.field == 'rated_id' and c.conditions.get('tc_deg_c') is None:
            questions.append(f'{c.constraint_id}：请明确 Datasheet 额定连续电流的 Tc 条件。')
        if c.field == 'voltage_fraction' and context.bus_voltage_v is None:
            questions.append(f'{c.constraint_id}：电压比例约束需要母线电压。')
    return questions


def matches_conditions(record, requested: dict) -> bool:
    return all(value is not None and record.conditions.get(key) is not None and record.conditions[key] == value
               for key, value in requested.items())


def threshold(observed: Decimal, operator: str, required: Decimal) -> str:
    return 'pass' if {'>=': observed >= required, '<=': observed <= required, '==': observed == required}[operator] else 'reject'


def check_constraint(device: Device, constraint: Constraint, request: Requirement) -> GateResult:
    c = constraint
    result = GateResult(device_id=device.device_id, gate_id='gate_3', constraint_id=c.constraint_id,
                        source_span=c.source_span, status='unknown', reason_code='missing_record_or_conditions')
    if c.field in {'cooling_type', 'package_code'}:
        result.observed_value = getattr(device, c.field)
        result.evidence_ids = device.evidence_ids.get(c.field, [])
        if result.observed_value is not None:
            result.status = 'pass' if result.observed_value == c.value else 'reject'
            result.reason_code = 'exact_metadata_match'
        else:
            result.reason_code = 'missing_' + c.field
            result.warnings.append('未确认字段：' + c.field + '；原因：' + device.missing_fields.get(c.field, 'not_disclosed'))
        return result
    if c.field == 'actual_current_a':
        result.reason_code = 'actual_current_thermal_waveform_not_verified'
        return result
    name = {'device_vds_rating_min_v': 'vds', 'voltage_fraction': 'vds', 'rated_id': 'id', 'rds_on': 'rds_on', 'tj_min': 'tj', 'tj_max': 'tj'}[c.field]
    value_type = c.value_type if name == 'rds_on' else ('min' if c.field == 'tj_min' else 'max')
    if c.field == 'device_vds_rating_min_v':
        if c.voltage_basis == 'voltage_class':
            # 没有独立类别记录的旧 GaN 资料可用连续额定值支持等级筛选；
            # 显式类别缺失、条件不符或歧义时，不转而选择更有利的其他记录。
            if any(p.name == 'voltage_class' for p in device.parameters):
                name, value_type = 'voltage_class', 'nominal'
            result.warnings.append('仅核对器件电压等级；不证明连续母线或最大重复工作应力满足。')
        elif c.voltage_basis == 'breakdown_minimum':
            name, value_type = 'vds_breakdown', 'min'
            result.warnings.append('仅核对所列测试条件下的击穿电压下限；不作为连续工作额定值。')
        else:
            result.warnings.append('仅核对 Datasheet 连续额定值及所列条件，不保证实际连续工作能力。')
    rating_kind = 'continuous' if name in {'vds', 'id', 'tj'} else ('not_applicable' if name in {'voltage_class', 'vds_breakdown'} else None)
    available = [p for p in device.parameters if p.name == name and p.value_type == value_type
                 and (rating_kind is None or p.rating_kind == rating_kind)]
    records = [p for p in available if matches_conditions(p, c.conditions)]
    if len(records) != 1:
        result.reason_code = 'ambiguous_record' if records else 'missing_record_or_conditions'
        result.parameter_ids = [p.parameter_id for p in available]
        result.evidence_ids = sorted({p.evidence_id for p in available})
        if available:
            result.warnings.append('请求条件无法唯一匹配：' + str(c.conditions) + '；可用记录条件：' + str([p.conditions for p in available]))
        else:
            result.warnings.append('未找到所需参数/值类型/额定语义：' + name + '/' + str(value_type))
        return result
    p = records[0]
    result.parameter_ids = [p.parameter_id]
    result.evidence_ids = [p.evidence_id]
    result.observed_value = p.value
    if p.value is None:
        result.reason_code = p.missing_reason
        return result
    if c.field == 'voltage_fraction':
        observed = Decimal(str(request.operating_context.bus_voltage_v))
        required = convert(c.value, c.unit, 'dimensionless') * convert(p.value, p.unit, 'V')
        result.observed_value = float(observed)
    elif name == 'tj':
        observed, required = temperature(p.value, p.unit), temperature(c.value, c.unit)
    else:
        target = {'vds': 'V', 'voltage_class': 'V', 'vds_breakdown': 'V', 'id': 'A', 'rds_on': 'ohm'}[name]
        observed, required = convert(p.value, p.unit, target), convert(c.value, c.unit, target)
    result.status = threshold(observed, c.operator, required)
    result.reason_code = 'datasheet_threshold'
    if observed == required and name not in {'voltage_class', 'vds_breakdown'}:
        result.warnings.append('恰等于所检查的资料边界；没有额外工程裕量。')
    if name == 'id':
        result.warnings.append('仅核对 Datasheet 额定连续电流及所列条件，不保证实际电流承载。')
    return result


def evaluate_device(device: Device, request: Requirement) -> list[GateResult]:
    results = []
    continuous = [p for p in device.parameters if p.name == 'vds' and p.rating_kind == 'continuous' and p.value_type == 'max']
    for field in ('bus_voltage_v', 'max_repetitive_voltage_v'):
        stress = getattr(request.operating_context, field)
        result = GateResult(device_id=device.device_id, gate_id='gate_1', constraint_id='context.' + field,
                            source_span=request.raw_text, status='not_applicable' if stress is None else 'unknown', reason_code='not_supplied' if stress is None else 'missing_continuous_rating')
        if stress is not None:
            result.parameter_ids = [p.parameter_id for p in continuous]
            result.evidence_ids = sorted({p.evidence_id for p in continuous})
            if len(continuous) > 1:
                result.reason_code = 'ambiguous_continuous_rating'
        if stress is not None and len(continuous) == 1 and continuous[0].value is not None:
            p = continuous[0]
            limit = convert(p.value, p.unit, 'V')
            result.status = threshold(Decimal(str(stress)), '<=', limit)
            result.reason_code = 'continuous_voltage_boundary'
            result.observed_value = p.value
            result.parameter_ids = [p.parameter_id]
            result.evidence_ids = [p.evidence_id]
            result.warnings.append('仅核对所列条件下的连续额定边界；未验证实际工况、开关过冲、SOA或热设计。')
            if Decimal(str(stress)) == limit:
                result.warnings.append('工作应力等于绝对额定边界；未验证过冲和工程裕量。')
        results.append(result)
    # 当前真实语料只有待限定适用范围的原文；不将80%自动解释成统一规则。
    context_ids = device.evidence_ids.get('derating_review_context', [])
    derating = GateResult(device_id=device.device_id, gate_id='gate_2', constraint_id='manufacturer_recommendation',
                          source_span='厂商证据', status='unknown' if context_ids else 'not_applicable',
                          reason_code='recommendation_scope_not_encoded' if context_ids else 'no_recommendation', evidence_ids=context_ids)
    if context_ids:
        derating.warnings.append('额定值页含降额建议；需按原文确认适用范围，未施加统一百分比门槛。')
    for p in device.parameters:
        if p.name == 'voltage_fraction' and p.rating_kind == 'recommended' and p.value is not None and len(continuous) == 1 and continuous[0].value is not None:
            derating.parameter_ids.append(p.parameter_id)
            derating.evidence_ids.append(p.evidence_id)
            derating.reason_code = 'scoped_voltage_recommendation'
            bus = request.operating_context.bus_voltage_v
            derating.status = 'unknown' if bus is None else 'pass'
            if bus is not None and Decimal(str(bus)) > convert(p.value, p.unit, 'dimensionless') * convert(continuous[0].value, continuous[0].unit, 'V'):
                derating.warnings.append('超过该器件所记录的电压降额建议；仅警告。')
    results.append(derating)
    results.extend(check_constraint(device, c, request) for c in request.hard_constraints)
    return results


def query_devices(devices: list[Device], request: Requirement) -> dict:
    questions = gate_zero(request)
    if questions:
        return {'status': 'needs_clarification', 'clarification_questions': questions, 'candidates': [], 'rejected': [], 'unresolved': [], 'gate_results': []}
    result = {'status': 'evaluated', 'clarification_questions': [], 'candidates': [], 'rejected': [], 'unresolved': [], 'gate_results': []}
    for device in devices:
        rows = evaluate_device(device, request)
        statuses = {row.status for row in rows if row.gate_id != 'gate_2'}
        group = 'rejected' if 'reject' in statuses else ('unresolved' if 'unknown' in statuses else 'candidates')
        result[group].append(device.device_id)
        result['gate_results'].extend(row.model_dump(mode='json') for row in rows)
    for key in ('candidates', 'rejected', 'unresolved'):
        result[key].sort()
    result['status'] = 'evaluated' if result['candidates'] else ('insufficient_information' if result['unresolved'] else 'no_feasible_candidate')
    return result

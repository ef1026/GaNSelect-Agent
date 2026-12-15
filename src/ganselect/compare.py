"""Gate 4：只比较明确兼容的记录；不推导总损耗或效率。"""
from ganselect.rules import matches_conditions
from ganselect.schemas import Device, ParameterRecord
from ganselect.units import PARAMETER_UNITS, convert


ESSENTIAL = {'rds_on': {'tj_deg_c', 'id_a'}, 'qg': {'id_a', 'vgs_start_v', 'vgs_end_v'}, 'qoss': {'vds_start_v', 'vds_end_v', 'vgs_v'}}


def compare_records(records: list[ParameterRecord]) -> dict:
    result = {'status': 'unknown', 'parameter_ids': [p.parameter_id for p in records],
              'evidence_ids': sorted({p.evidence_id for p in records}), 'differences': [], 'lower_device_ids': []}
    if len(records) < 2 or any(p.value is None for p in records):
        result['differences'] = ['missing_value_or_record']
        return result
    if len({p.name for p in records}) != 1 or records[0].name not in ESSENTIAL:
        result['differences'] = ['parameter_name']
        return result
    if len({p.value_type for p in records}) != 1:
        result.update(status='not_directly_comparable', differences=['value_type'])
        return result
    conditions = []
    for p in records:
        c = dict(p.conditions)
        required = ESSENTIAL[p.name]
        if any(c.get(k) is None for k in required):
            result['differences'] = ['missing_conditions']
            return result
        if p.name == 'qg' and c.get('vds_v') is None and c.get('vdd_v') is None:
            result['differences'] = ['missing_conditions']
            return result
        # VDD与VDS保留各自字段，后续逐键比较，不能互相替代。
        if p.name == 'rds_on':
            if c.get('vgs_v') is None and c.get('ig_a') is None:
                result['differences'] = ['missing_gate_drive']
                return result
            # 明确以IG表征时，未披露VGS不冒充已知VGS；比较保留IG驱动条件。
            if c.get('ig_a') is not None and c.get('vgs_v') is None:
                c.pop('vgs_v', None)
        if any(v is None for v in c.values()):
            result['differences'] = ['missing_conditions']
            return result
        conditions.append(c)
    keys = set().union(*(c.keys() for c in conditions))
    differences = sorted(k for k in keys if any(c.get(k) != conditions[0].get(k) for c in conditions[1:]))
    if differences:
        result.update(status='not_directly_comparable', differences=differences)
        return result
    values = [convert(p.value, p.unit, PARAMETER_UNITS[p.name]) for p in records]
    result.update(status='comparable', lower_device_ids=sorted(p.device_id for p, v in zip(records, values) if v == min(values)))
    return result


def compare_devices(devices: list[Device], metrics: list[dict], mode: str = 'balanced') -> dict:
    if mode not in {'conduction', 'high_frequency', 'balanced'}:
        raise ValueError('unsupported_comparison_mode')
    rows = []
    usable = []
    for metric in metrics:
        if metric['name'] not in ESSENTIAL:
            raise ValueError('unsupported_metric')
        selected = []
        displayed = []
        for d in devices:
            matches = [p for p in d.parameters if p.name == metric['name'] and p.value_type == metric['value_type'] and matches_conditions(p, metric.get('conditions', {}))]
            displayed.append({'device_id': d.device_id, 'records': [p.model_dump(mode='json') for p in matches]})
            if len(matches) == 1:
                selected.append(matches[0])
        comparison = compare_records(selected) if len(selected) == len(devices) else {'status': 'unknown', 'parameter_ids': [p.parameter_id for p in selected], 'evidence_ids': [p.evidence_id for p in selected], 'differences': ['missing_or_ambiguous_record'], 'lower_device_ids': []}
        rows.append({'metric': metric, 'records': displayed, **comparison})
        if comparison['status'] == 'comparable':
            usable.append({p.device_id: convert(p.value, p.unit, PARAMETER_UNITS[p.name]) for p in selected})
    pareto = []
    if mode == 'balanced' and len(usable) >= 2:
        for d in devices:
            dominated = any(all(axis[other.device_id] <= axis[d.device_id] for axis in usable) and any(axis[other.device_id] < axis[d.device_id] for axis in usable) for other in devices if other != d)
            if not dominated:
                pareto.append(d.device_id)
    order = {'conduction': ['rds_on','qg','qoss'], 'high_frequency':['qg','qoss','rds_on'], 'balanced':['rds_on','qg','qoss']}[mode]
    rows.sort(key=lambda r: order.index(r['metric']['name']))
    return {'mode': mode, 'metrics': rows, 'pareto_device_ids': sorted(pareto), 'pareto_dimensions': [r['metric'] for r in rows if r['status']=='comparable'] if pareto else [], 'limitation':'只比较所列资料条件和可比维度；不代表总损耗、效率或全局最佳。'}

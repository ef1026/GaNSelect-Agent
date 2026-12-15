"""E22 明确合成电压语义数据；不对应真实器件，不写入正式语料。"""
from ganselect.schemas import Device, ParameterRecord, Requirement


def voltage_record(name, value=650, *, suffix=None, unit='V', value_type=None,
                   rating_kind=None, conditions=None):
    defaults = {'voltage_class':('nominal','not_applicable'),
                'vds_breakdown':('min','not_applicable'), 'vds':('max','continuous')}
    kind, rating = defaults[name]
    suffix = suffix or name
    return ParameterRecord(synthetic=True, parameter_id='SYN_VOLTAGE_'+suffix,
                           device_id='SYN_VOLTAGE_DEVICE', name=name, value=value, unit=unit,
                           original_value_text=f'{value} {unit} (synthetic)',
                           value_type=value_type or kind, rating_kind=rating_kind or rating,
                           conditions=conditions or {}, evidence_id='SYN_EVIDENCE_'+suffix,
                           missing_reason='not_disclosed' if value is None else None)


def voltage_device(*records):
    return Device(synthetic=True, device_id='SYN_VOLTAGE_DEVICE', manufacturer='Infineon',
                  technology_family='synthetic', package_code=None, cooling_type=None,
                  evidence_ids={}, missing_fields={'package_code':'not_reviewed','cooling_type':'not_reviewed'},
                  parameters=list(records), review_notes='Synthetic voltage semantics unit fixture only')


def voltage_request(required=650, *, unit='V', conditions=None, bus=None, repetitive=None,
                    fraction=None, voltage_phrase='最低耐压等级'):
    span = f'{voltage_phrase}至少{required} {unit}'
    constraints = [{'constraint_id':'grade', 'field':'device_vds_rating_min_v',
                    'operator':'>=', 'value':required, 'unit':unit,
                    'conditions':conditions or {}, 'source_span':span}]
    if fraction is not None:
        constraints.append({'constraint_id':'fraction', 'field':'voltage_fraction',
                            'operator':'<=', 'value':fraction, 'unit':'dimensionless',
                            'source_span':'合成连续额定值比例要求'})
    return Requirement(raw_text=f'合成测试：{span}。',
                       hard_constraints=constraints,
                       operating_context={'bus_voltage_v':bus,'max_repetitive_voltage_v':repetitive})

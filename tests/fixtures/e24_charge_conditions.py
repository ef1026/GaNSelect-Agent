"""E24 合成条件与量值；不对应任何真实器件，不写入正式语料。"""
from ganselect.fact_check import FactQuestion
from ganselect.schemas import ParameterRecord, Requirement
from gates import synthetic_devices


def charge_question(sweep='VGS=0 to 18 V', parameter='qg', kind='typ'):
    label = 'Qg' if parameter == 'qg' else 'Qoss'
    wording = {'typ':'典型值', 'max':'最大值', None:''}[kind]
    conditions = ({'tj_deg_c':25, 'vdd_v':400, 'id_a':10, 'vgs_start_v':0, 'vgs_end_v':18}
                  if parameter == 'qg' else {'tj_deg_c':25})
    context = f'Tj=25°C、VDD=400 V、ID=10 A、{sweep}' if parameter == 'qg' else 'Tj=25°C'
    raw = f'SYN_A 在 {context} 的 {label}{wording}是多少？'
    return FactQuestion(request_kind='fact_check', raw_text=raw, device_id='SYN_A',
                        parameter_name=parameter, value_type=kind, conditions=conditions,
                        parameter_source_span=label+wording)


def charge_record(device_id='SYN_A', name='qg', value=32, unit='nC'):
    conditions = ({'tj_deg_c':25, 'vdd_v':400, 'id_a':10, 'vgs_start_v':0, 'vgs_end_v':18}
                  if name == 'qg' else {'tj_deg_c':25, 'vds_start_v':0, 'vds_end_v':400, 'vgs_v':0})
    return ParameterRecord(synthetic=True, parameter_id=device_id+'_'+name.upper(),
                           device_id=device_id, name=name, value=value, unit=unit,
                           original_value_text=f'{value} {unit} (synthetic)', value_type='typ',
                           rating_kind='not_applicable', conditions=conditions,
                           evidence_id=device_id+'_EV_'+name.upper())


def charge_only_device_and_request():
    device = synthetic_devices()[0]
    device.parameters = [charge_record(), charge_record(name='qoss')]
    device.cooling_type = None
    device.missing_fields['cooling_type'] = 'not_reviewed'
    request = Requirement.model_validate({
        'raw_text':'合成测试：400 V母线，必须顶面散热。',
        'operating_context':{'bus_voltage_v':400},
        'hard_constraints':[{'constraint_id':'cooling', 'field':'cooling_type', 'operator':'==',
                             'value':'top_side', 'source_span':'必须顶面散热'}]})
    return device, request

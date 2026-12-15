"""E06 明确合成数据：只供纯函数单元测试，禁止写入生产库。"""
from ganselect.schemas import Device, Evidence, ParameterRecord, Requirement


def synthetic_devices():
    devices = []
    for letter, current, cooling, typ, maximum, qg in [('A', 20, 'top_side', .05, .065, 5e-9), ('B', 15, 'bottom_side', .08, .1, 3e-9), ('C', None, 'top_side', .04, None, 4e-9)]:
        records = []
        def add(suffix, name, value, unit, value_type='max', rating_kind='continuous', conditions=None):
            records.append(ParameterRecord(synthetic=True, parameter_id=f'SYN_{letter}_{suffix}', device_id=f'SYN_{letter}', name=name, value=value, unit=unit, original_value_text=f'{value} {unit} (synthetic)', value_type=value_type, rating_kind=rating_kind, conditions=conditions or {}, evidence_id=f'SYN_EV_{letter}_{suffix}', missing_reason='not_disclosed' if value is None else None))
        add('VDS', 'vds', 650, 'V')
        add('ID', 'id', current, 'A', conditions={'tc_deg_c': 25})
        for kind, value in [('typ',typ), ('max', maximum)]:
            add('RDS_' + kind, 'rds_on', value, 'ohm', kind, 'not_applicable', {'tj_deg_c':25,'vgs_v':3,'id_a':10})
        add('QG', 'qg', qg, 'C', 'typ', 'not_applicable', {'vds_v':400,'id_a':10,'vgs_start_v':0,'vgs_end_v':5 if letter == 'C' else 3})
        if letter != 'C':
            add('TJ_MIN','tj',-40,'degC','min')
            add('TJ_MAX','tj',150,'degC')
        if letter == 'A':
            add('TRANS','vds',900,'V','max','transient',{'pulse_duration_s':1e-6})
            add('DERATING','voltage_fraction',.8,'dimensionless','nominal','recommended',{'scope':'SYN_A only, continuous bus (synthetic)'})
        devices.append(Device(synthetic=True, device_id=f'SYN_{letter}', manufacturer='Infineon', technology_family='synthetic', package_code='SYN_PACKAGE', cooling_type=cooling, evidence_ids={'cooling_type':[f'SYN_EV_{letter}_COOLING']}, missing_fields={}, parameters=records, review_notes='synthetic fixture'))
    return devices


def synthetic_evidence(devices):
    ids = {p.evidence_id for d in devices for p in d.parameters} | {e for d in devices for values in d.evidence_ids.values() for e in values}
    return [Evidence(synthetic=True, evidence_id=e, document_id='SYN_DOCUMENT', pdf_page=1, printed_page=None, section_or_table='synthetic table', quote='Synthetic software test evidence, not device facts.') for e in sorted(ids)]


def default_request():
    return Requirement.model_validate({'raw_text':'合成测试：400V母线、650V等级、顶面散热、额定10A、电阻max不超过70mΩ。', 'operating_context':{'bus_voltage_v':400}, 'hard_constraints':[
        {'constraint_id':'voltage','field':'device_vds_rating_min_v','operator':'>=','value':650,'unit':'V','source_span':'人工测试输入'},
        {'constraint_id':'cooling','field':'cooling_type','operator':'==','value':'top_side','source_span':'人工测试输入'},
        {'constraint_id':'current','field':'rated_id','operator':'>=','value':10,'unit':'A','conditions':{'tc_deg_c':25},'source_span':'人工测试输入'},
        {'constraint_id':'resistance','field':'rds_on','operator':'<=','value':70,'unit':'mOhm','value_type':'max','conditions':{'tj_deg_c':25,'vgs_v':3,'id_a':10},'source_span':'人工测试输入'}]})

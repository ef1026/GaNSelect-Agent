from ganselect.compare import compare_devices, compare_records


def record(device,name,kind='typ'):
    return next(p for p in device.parameters if p.name==name and p.value_type==kind)


def test_tradeoff(devices):
    result=compare_devices(devices[:2],[{'name':'rds_on','value_type':'typ'},{'name':'qg','value_type':'typ'}])
    assert result['metrics'][0]['lower_device_ids']==['SYN_A']
    assert result['metrics'][1]['lower_device_ids']==['SYN_B']
    assert result['pareto_device_ids']==['SYN_A','SYN_B']


def test_drive_temperature_and_type(devices):
    a,b,c=devices
    assert compare_records([record(a,'qg'),record(c,'qg')])['differences']==['vgs_end_v']
    record(a,'rds_on').conditions['tj_deg_c']=125
    result=compare_records([record(a,'rds_on'),record(b,'rds_on')])
    assert result['status']=='not_directly_comparable'
    assert result['differences']==['tj_deg_c']
    assert compare_records([record(b,'rds_on'),record(b,'rds_on','max')])['differences']==['value_type']


def test_unknown_conditions(devices):
    a,b,c=devices
    record(c,'qg').conditions={}
    assert compare_records([record(a,'qg'),record(c,'qg')])['status']=='unknown'
    record(a,'qg').conditions={}
    assert compare_records([record(a,'qg'),record(c,'qg')])['status']=='unknown'


def test_missing_and_preferences(devices):
    for mode in ['conduction','high_frequency','balanced']:
        result=compare_devices(devices,[{'name':'rds_on','value_type':'max'},{'name':'qoss','value_type':'typ'}],mode)
        assert all(m['status']=='unknown' and not m['lower_device_ids'] for m in result['metrics'])
        assert not result['pareto_device_ids']

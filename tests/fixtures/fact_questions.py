"""事实核对的合成资料与问题，仅供测试。"""
from types import SimpleNamespace
from ganselect.fact_check import FactQuestion


def question():
    return FactQuestion(request_kind='fact_check',raw_text='SYN_A typical resistance 51 mOhm at 25C 3V 10A; exceeds 50.5 mOhm?',
        device_id='SYN_A',parameter_name='rds_on',value_type='typ',conditions={'tj_deg_c':25,'vgs_v':3,'id_a':10},
        parameter_source_span='typical resistance 51 mOhm at 25C 3V 10A',claimed_value=51,claimed_unit='mOhm',claimed_source_span='51 mOhm',
        threshold_value=50.5,threshold_unit='mOhm',threshold_source_span='exceeds 50.5 mOhm',comparison_operator='>')


def repository(devices):
    return SimpleNamespace(devices=devices,refresh=lambda:None,corpus_fingerprint='SYNTHETIC',source_fingerprint='SYNTHETIC',
        evidence_bundle=lambda ids:[{'synthetic':True,'evidence_id':eid,'quote':'SYNTHETIC test evidence'} for eid in ids])

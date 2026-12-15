import pytest
from ganselect.fact_check import FactQuestion,compute_fact_result,verify_fact
from fact_questions import question,repository


def test_false_memory_is_not_truth(devices):
    repo=repository(devices);q=question()
    result=compute_fact_result(repo,q)
    assert result['comparison']['actual_value']=='0.05'
    assert result['comparison']['claimed_value_conflict'] is True
    assert result['comparison']['threshold_result'] is False
    assert verify_fact(repo,q,result)['status']=='verified'
    result['comparison']['actual_value']='0.051'
    with pytest.raises(ValueError,match='fact_verification_mismatch'):
        verify_fact(repo,q,result)


def test_unknown_conditions_and_no_typ_to_max(devices):
    q=question();q.device_id='SYN_C';q.raw_text=q.raw_text.replace('SYN_A','SYN_C');q.value_type='max'
    assert compute_fact_result(repository(devices),q)['status']=='insufficient_information'
    q=question();q.conditions['tj_deg_c']=150.0
    assert compute_fact_result(repository(devices),q)['status']=='insufficient_information'


def test_question_source_and_unit_rejected():
    data=question().model_dump();data['threshold_unit']='nC'
    with pytest.raises(ValueError): FactQuestion.model_validate(data)
    data=question().model_dump();data['claimed_source_span']='SYNTHETIC not in source'
    with pytest.raises(ValueError): FactQuestion.model_validate(data)


def test_old_question_rejects_result(devices):
    repo=repository(devices);q=question();result=compute_fact_result(repo,q)
    q.threshold_value=55.0
    with pytest.raises(ValueError,match='request_version_mismatch'):
        verify_fact(repo,q,result)

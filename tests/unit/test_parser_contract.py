"""解析入口边界测试，不调用模型。"""
import pytest
from ganselect.agent import validate_model_requirement
from ganselect.schemas import Requirement


def test_raw_input_cannot_be_rewritten():
    with pytest.raises(ValueError,match='raw_text_mismatch'):
        validate_model_requirement(Requirement(raw_text='400V'),'800V')


def test_model_cannot_bypass_span_validation(request_data):
    assert request_data.input_source=='manual'
    with pytest.raises(ValueError,match='source_span'):
        validate_model_requirement(request_data,request_data.raw_text)


def test_valid_model_requirement():
    req=Requirement(raw_text='400V母线',operating_context={'bus_voltage_v':400})
    parsed=validate_model_requirement(req,'400V母线')
    assert parsed.input_source=='model'
    assert parsed.operating_context.switching_frequency_hz is None


def test_service_failure_redacts_body_and_counts_attempt(monkeypatch,tmp_path):
    import json
    from pathlib import Path
    import ganselect.agent as module
    config=module.ModelConfig(provider='synthetic',base_url='https://example.invalid/v1',model='SYNTHETIC',parser_request_limit=3,parser_retries=2,timeout_seconds=1,max_output_tokens=100)
    monkeypatch.setattr(module,'load_model_config',lambda root:(config,'SYNTHETIC_SECRET'))
    async def failing(text,config,key,prompt,usage,attempts):
        attempts['count']+=1
        raise RuntimeError('SYNTHETIC_SECRET must not reach logs')
    monkeypatch.setattr(module,'_parse',failing)
    prompt=tmp_path/'src/ganselect/prompts/parse_requirements.md'
    prompt.parent.mkdir(parents=True)
    prompt.write_text('Synthetic prompt')
    result=module.parse_requirements('Synthetic input',tmp_path)
    assert result['status']=='model_service_error'
    assert result['usage']['model_requests']==1
    assert result['usage']['input_tokens'] is None
    assert 'SYNTHETIC_SECRET' not in json.dumps(result)
    assert 'SYNTHETIC_SECRET' not in (Path(result['output_path'])/'parser_result.json').read_text()

"""家族路由和零调用边界；只使用合成请求，不调用模型。"""
import json
from types import SimpleNamespace

import pytest

from ganselect import agent
from ganselect.corpus_scope import corpus_paths, resolve_scope
from ganselect.schemas import Requirement
from ganselect.tools import ToolController


@pytest.mark.parametrize('text,scope', [
    ('选择SiC器件','sic'), ('必须GaN','gan'), ('碳化硅','sic'), ('氮化镓','gan'),
    ('IMW65R048M1H电阻','sic'), ('IGLT65R055D2电阻','gan'),
    ('没有给家族的合成输入','gan'),
    ('必须SiCMOSFET','sic'), ('必须GaNMOSFET','gan'),
])
def test_explicit_family_or_exact_part_routes_without_model(text, scope):
    assert resolve_scope(text) == scope
    assert Requirement(raw_text=text).corpus_scope == scope


@pytest.mark.parametrize('text,selected', [
    ('选择SiC器件','gan'), ('选择GaN器件','sic'),
    ('GaN和SiC都选',None), ('IMW65R048M1H和IGLT65R055D2',None),
    ('必须SiCMOSFET','gan'), ('必须GaNMOSFET','sic'),
])
@pytest.mark.parametrize('kind',['ask','parse_requirements'])
def test_scope_conflict_is_clarification_without_credentials_or_model(tmp_path, monkeypatch, text, selected, kind):
    monkeypatch.setattr(agent,'load_model_config',lambda *_:pytest.fail('scope conflict accessed credentials'))
    result=getattr(agent,kind)(text,root=tmp_path,corpus_scope=selected)
    assert result['status']=='needs_clarification' and result['requirements'] is None
    assert result['model_requests']==0 and result['tool_attempts']==0
    assert not (tmp_path/'outputs/runs/sessions').exists()
    assert not list((tmp_path/'outputs/runs').rglob('report.md'))


def test_session_cannot_switch_corpus_or_change_old_session(tmp_path,monkeypatch):
    session='a'*32
    path=tmp_path/'outputs/runs/sessions'/(session+'.json')
    path.parent.mkdir(parents=True)
    path.write_text(json.dumps({'session_id':session,'user_turns':['选择SiC器件'],'corpus_scope':'sic'}))
    before=path.read_bytes()
    monkeypatch.setattr(agent,'load_model_config',lambda *_:pytest.fail('scope switch called model'))
    result=agent.ask('改为GaN',session_id=session,root=tmp_path)
    assert result['status']=='needs_clarification' and result['model_requests']==0
    assert path.read_bytes()==before


@pytest.mark.parametrize('scope,phrase',[('sic','必须SiC'),('gan','只接受氮化镓'),('sic','必须SiCMOSFET'),('gan','必须GaNMOSFET')])
def test_explicit_family_hard_clause_is_bound_to_scope(scope,phrase):
    text=phrase+'，最低耐压等级至少650 V。'
    request=Requirement(raw_text=text,hard_constraints=[{
        'constraint_id':'grade','field':'device_vds_rating_min_v','operator':'>=',
        'value':650,'unit':'V','source_span':'最低耐压等级至少650 V'}])
    assert agent.validate_model_requirement(request,text).corpus_scope==scope


def test_model_cannot_invent_sic_when_user_selected_no_family():
    text='最低耐压等级至少650 V。'
    request=Requirement(raw_text=text,corpus_scope='sic',hard_constraints=[{
        'constraint_id':'grade','field':'device_vds_rating_min_v','operator':'>=',
        'value':650,'unit':'V','source_span':'最低耐压等级至少650 V'}])
    with pytest.raises(ValueError,match='corpus_scope_mismatch'):
        agent.validate_model_requirement(request,text)
    assert agent.validate_model_requirement(request,text,corpus_scope='sic').corpus_scope=='sic'


def test_tool_controller_rejects_request_repository_scope_mismatch():
    request=Requirement(raw_text='选择SiC器件')
    with pytest.raises(ValueError,match='corpus_scope_mismatch'):
        ToolController(SimpleNamespace(corpus_scope='gan'),request)


def test_fixed_paths_never_alias_databases(tmp_path):
    gan=corpus_paths(tmp_path,'gan');sic=corpus_paths(tmp_path,'sic')
    assert all(g!=s for g,s in zip(gan,sic))
    with pytest.raises(ValueError,match='unsupported_corpus_scope'):
        corpus_paths(tmp_path,'../gan')

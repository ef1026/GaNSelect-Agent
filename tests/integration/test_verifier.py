"""E08 故障逐一注入拟输出对象；原始真值不改。"""
import pytest

from ganselect.ingest import project_root
from ganselect.pipeline import compute_result
from ganselect.report import render_report
from ganselect.repository import Repository, build
from ganselect.schemas import Requirement
from ganselect.verifier import optional_explanations, verify_recommendation


@pytest.fixture
def prepared():
    root=project_root()
    build(root)
    repo=Repository(root)
    request=Requirement.model_validate_json((root/'examples/selection_request.json').read_text())
    return repo,request,compute_result(repo,request)


@pytest.mark.corpus
@pytest.mark.parametrize('fault,reason', [('value','verification_mismatch:claims'),('citation','verification_mismatch:claims'),('condition','verification_mismatch:claims'),('revision','verification_mismatch:evidence'),('hash','verification_mismatch:evidence'),('missing','verification_mismatch:evidence'),('unregistered','unregistered_claim_id'),('old_request','request_version_mismatch'),('candidate','verification_mismatch:candidates'),('fake_verified','unregistered_output_field')])
def test_fault_blocked(prepared,fault,reason):
    repo,request,proposed=prepared
    fact=next(c for c in proposed['claims'] if c['claim_type']=='fact')
    if fault=='value': fact['record']['value']=12345
    elif fault=='citation':
        other=next(c for c in proposed['claims'] if c['claim_type']=='fact' and c['device_ids']!=fact['device_ids'])
        fact['evidence_ids']=other['evidence_ids']
    elif fault=='condition': fact['record']['conditions']['tj_deg_c']=999
    elif fault=='revision': proposed['evidence'][0]['revision']='forged'
    elif fault=='hash': proposed['evidence'][0]['sha256']='0'*64
    elif fault=='missing': proposed['evidence']=[]
    elif fault=='unregistered': fact['claim_id']='arbitrary_efficiency_claim'
    elif fault=='old_request': request.hard_constraints[0].value=651.0
    elif fault=='candidate': proposed['candidates'].append('IGT65R025D2')
    else: proposed['verified']=True
    with pytest.raises(ValueError,match=reason):
        verify_recommendation(repo,request,proposed)
    with pytest.raises(ValueError,match=reason):
        render_report(repo,request,proposed)


@pytest.mark.corpus
def test_optional_missing_keeps_verified_base(prepared):
    repo,request,proposed=prepared
    cid=next(iter(repo.general_claims))
    assert optional_explanations(repo,[cid],set())=={'claims':[],'omitted':[{'claim_id':cid,'reason':'optional_evidence_not_retrieved'}]}
    assert verify_recommendation(repo,request,proposed)['status']=='verified'
    with pytest.raises(ValueError,match='unregistered_claim_id'):
        optional_explanations(repo,['invented'],set())

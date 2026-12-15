"""Gate 5：从当前事实和当前需求重算，拒绝数值/引用/版本/派生结论漂移。"""
from ganselect.repository import Repository, canonical, digest
from ganselect.schemas import Requirement


def verify_recommendation(repo: Repository, request: Requirement, proposed: dict) -> dict:
    from ganselect.pipeline import compute_result
    expected = compute_result(repo,request,proposed.get("explanation_query"))
    if proposed.get('request_version') != expected['request_version']:
        raise ValueError('request_version_mismatch：需求已改变，必须重新计算')
    if proposed.get('corpus_fingerprint') != expected['corpus_fingerprint']:
        raise ValueError('corpus_fingerprint_mismatch')
    allowed = {c['claim_id'] for c in expected['claims']}
    if any(c.get('claim_id') not in allowed for c in proposed.get('claims', [])):
        raise ValueError('unregistered_claim_id')
    for key in expected:
        if canonical(proposed.get(key)) != canonical(expected[key]):
            raise ValueError('verification_mismatch:' + key)
    if set(proposed) != set(expected):
        raise ValueError('unregistered_output_field')
    return {'status':'verified','verified_digest':digest(expected),'result':expected}


def optional_explanations(repo: Repository, claim_ids: list[str], available_evidence_ids: set[str]) -> dict:
    """可选解释缺检索证据时只省略解释，不改变基本选择或补造原文。"""
    result = {'claims':[], 'omitted':[]}
    for cid in claim_ids:
        if cid not in repo.general_claims:
            raise ValueError('unregistered_claim_id')
        claim = repo.general_claims[cid]
        required = {e['evidence_id'] for e in repo.evidence_bundle(claim['evidence_ids'])}
        if not required <= available_evidence_ids:
            result['omitted'].append({'claim_id':cid,'reason':'optional_evidence_not_retrieved'})
        else:
            result['claims'].append(claim)
    return result

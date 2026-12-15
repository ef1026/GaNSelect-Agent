"""离线确定性闭环；最终报告必须重新通过 Gate 5。"""
import json
from datetime import datetime, timezone
from uuid import uuid4

from ganselect.compare import compare_devices
from ganselect.repository import RULE_VERSION, Repository, digest
from ganselect.rules import query_devices
from ganselect.schemas import Requirement


def compute_result(repo: Repository, request: Requirement, explanation_query: str | None = None) -> dict:
    # 从唯一事实入口刷新；旧来源/旧库不得沿用。
    request = Requirement.model_validate(request.model_dump(mode="json"))
    if request.corpus_scope != getattr(repo, 'corpus_scope', 'gan'):
        raise ValueError('corpus_scope_mismatch')
    repo.refresh()
    selection = query_devices(repo.devices, request)
    selected = [d for d in repo.devices if d.device_id in selection['candidates']]
    rds = next((c for c in request.hard_constraints if c.field == 'rds_on'), None)
    metrics = [{'name':'rds_on', 'value_type':rds.value_type if rds else 'typ', 'conditions':rds.conditions if rds else {}},
               {'name':'qg', 'value_type':'typ'}, {'name':'qoss', 'value_type':'typ'}]
    mode = next((p for p in request.soft_preferences if p in {'conduction','high_frequency','balanced'}), 'balanced')
    comparison = compare_devices(selected, metrics, mode) if len(selected) >= 2 else None
    parameter_ids = {pid for row in selection['gate_results'] for pid in row['parameter_ids']}
    evidence_ids = {eid for row in selection['gate_results'] for eid in row['evidence_ids']}
    if comparison:
        for metric in comparison['metrics']:
            for group in metric['records']:
                for record in group['records']:
                    parameter_ids.add(record['parameter_id'])
                    evidence_ids.add(record['evidence_id'])
    claims = []
    for pid in sorted(parameter_ids):
        p = repo.parameter(pid)
        claims.append({'claim_id':'fact.'+pid,'claim_type':'fact','device_ids':[p.device_id], 'parameter_ids':[pid], 'evidence_ids':[p.evidence_id], 'record':p.model_dump(mode='json')})
    for row in selection['gate_results']:
        claims.append({'claim_id':'gate.'+row['device_id']+'.'+row['constraint_id'], 'claim_type':'threshold','device_ids':[row['device_id']], 'parameter_ids':row['parameter_ids'], 'evidence_ids':row['evidence_ids'], 'derivation':row})
    if comparison:
        for i, metric in enumerate(comparison['metrics']):
            claims.append({'claim_id':f'comparison.{i}', 'claim_type':'comparison', 'device_ids':selection['candidates'], 'parameter_ids':metric['parameter_ids'], 'evidence_ids':metric['evidence_ids'], 'derivation':metric})
    explanation = None
    if explanation_query:
        from ganselect.retrieval import RetrievalRequest, retrieve_evidence
        from ganselect.verifier import optional_explanations
        retrieval = retrieve_evidence(repo, RetrievalRequest(query=explanation_query, source_type='application_note'))
        explanatory = optional_explanations(repo, retrieval['general_claim_ids'], {e['evidence_id'] for e in retrieval['evidence']})
        explanation = {'retrieval':retrieval, **explanatory}
        for claim in explanatory['claims']:
            claims.append({'claim_id':claim['claim_id'], 'claim_type':'general_principle', 'device_ids':[], 'parameter_ids':[], 'evidence_ids':claim['evidence_ids'], 'approved_claim':claim})
            evidence_ids.update(claim['evidence_ids'])
    warnings = ['资料筛选结果：通过仅表示已检查的 Datasheet 边界满足；开关过冲、SOA、热设计、寿命及实际电流承载未验证。']
    missing = [name for name in ['qg','qoss'] if not any(p.name == name for d in repo.devices for p in d.parameters)]
    if missing:
        warnings.append('当前已审核语料尚未采集：'+', '.join(missing)+'；没有记录不等于原PDF未披露，不能据此排名或预测效率。')
    return {'corpus_scope':request.corpus_scope, 'explanation_query':explanation_query, 'explanation':explanation, 'request_version':digest(request.model_dump(mode='json')), 'requirements':request.model_dump(mode='json'),
            'corpus_fingerprint':repo.corpus_fingerprint, 'rule_version':RULE_VERSION, 'model':'offline_deterministic',
            **selection, 'comparison':comparison, 'claims':claims, 'evidence':repo.evidence_bundle(sorted(evidence_ids)),
            'warnings':warnings}


def run_selection(repo: Repository, request: Requirement, explanation_query: str | None = None) -> dict:
    from ganselect.verifier import verify_recommendation
    from ganselect.report import render_report
    started = datetime.now(timezone.utc).isoformat()
    proposed = compute_result(repo,request,explanation_query)
    verified = verify_recommendation(repo,request,proposed)
    report = render_report(repo,request,verified['result'])
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ') + '_' + uuid4().hex[:8]
    output = repo.root / 'outputs/runs' / run_id
    output.mkdir(parents=True)
    artifacts = {'request.json':request.model_dump(mode='json'),'result.json':verified['result'], 'verification.json':{k:v for k,v in verified.items() if k!='result'}}
    for name,value in artifacts.items():
        (output/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (output/'report.md').write_text(report + f'\n运行 ID：`{run_id}`；开始时间（UTC）：{started}。\n',encoding='utf-8')
    events = [{'stage':'query_and_compare', 'started_at':started, 'request_version':proposed['request_version'], 'status':proposed['status']},
              {'stage':'verify', 'status':verified['status'], 'verified_digest':verified['verified_digest']},
              {'stage':'render', 'status':'completed', 'model_requests':0, 'completed_at':datetime.now(timezone.utc).isoformat()}]
    if proposed['explanation']:
        events.insert(1, {'stage':'retrieve_evidence', 'source_type':'application_note', 'query':explanation_query, 'hit_ids':[h.get('chunk_id',h.get('evidence_id')) for h in proposed['explanation']['retrieval']['hits']], 'claim_ids':proposed['explanation']['retrieval']['general_claim_ids']})
    (output/'trace.jsonl').write_text(''.join(json.dumps(e,ensure_ascii=False)+'\n' for e in events),encoding='utf-8')
    return {'run_id':run_id,'output_path':str(output),'corpus_scope':request.corpus_scope,'status':proposed['status'], 'candidates':proposed['candidates'], 'verified':True}

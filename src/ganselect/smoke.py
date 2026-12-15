"""十个固定功能场景的验收入口；复用业务层，不创建另一套规则。"""
import json
import os
from decimal import Decimal
from datetime import datetime, timezone
from pathlib import Path
import subprocess
import sys
from uuid import uuid4
import xml.etree.ElementTree as ET

import yaml
from ganselect.agent import ask
from ganselect.compare import compare_records
from ganselect.pipeline import compute_result
from ganselect.presentation import verified_run
from ganselect.repository import Repository, digest
from ganselect.retrieval import RetrievalRequest, retrieve_evidence
from ganselect.schemas import Requirement
from ganselect.units import convert
from ganselect.verifier import verify_recommendation


def require(condition, reason):
    if not condition:
        raise ValueError(reason)


def save(path, value):
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2)+'\n', encoding='utf-8')


def preflight(cases, repo):
    require(sorted(c['id'] for c in cases) == [f'S{i:02}' for i in range(1,11)], 'ten_unique_cases_required')
    for case in cases:
        require(case.get('oracle_status') == 'approved' and case.get('reviewer') and case.get('reviewed_at'), 'unreviewed_oracle:'+case['id'])
        require(case.get('source_fingerprint') == repo.source_fingerprint, 'stale_oracle:'+case['id'])
        require(bool(case.get('expected')) and bool(case.get('input_text') or case.get('turns')), 'incomplete_case:'+case['id'])


def check_selection(case, execution, result):
    expected = case['expected']
    for field, oracle in [('candidates','candidate_ids'), ('rejected','rejected_ids'), ('unresolved','unresolved_ids')]:
        if oracle in expected:
            require(sorted(result[field]) == sorted(expected[oracle]), 'wrong_'+field)
    evidence = {e['evidence_id'] for e in result['evidence']}
    require(set(expected.get('required_evidence_ids', [])) <= evidence, 'missing_expected_evidence')
    request = execution['requirements']
    constraints = request['hard_constraints']
    fields = {c['field']: c for c in constraints}
    ctx = request['operating_context']
    require(ctx['switching_frequency_hz'] is None and ctx['actual_current_a'] is None, 'invented_operating_condition')
    require(all(c['source_span'] in request['raw_text'] for c in constraints), 'invalid_source_span')
    # 显式检查全部器件与每项硬约束都有行，不仅检查报告关键词。
    devices = set(result['candidates']+result['rejected']+result['unresolved'])
    require(len(devices) == 6, 'missing_device_decision')
    for device in devices:
        rows = [g for g in result['gate_results'] if g['device_id'] == device]
        require({c['constraint_id'] for c in constraints} <= {g['constraint_id'] for g in rows}, 'incomplete_constraint_matrix')
        if device in result['candidates']:
            require(all(g['status'] == 'pass' for g in rows if g['constraint_id'] in {c['constraint_id'] for c in constraints}), 'unknown_as_pass')
    cid = case['id']
    if cid in {'S02','S03','S07'}:
        require(ctx['bus_voltage_v'] == 400, 'wrong_bus')
        voltage = fields['device_vds_rating_min_v']
        require(voltage['operator'] == '>=' and convert(voltage['value'], voltage['unit'], 'V') == (651 if cid == 'S07' else 650), 'changed_voltage_requirement')
    if cid == 'S02':
        require(set(fields) == {'device_vds_rating_min_v','cooling_type','rds_on'} and len(constraints) == 3, 'changed_hard_constraints')
        require(fields['cooling_type']['value'] == 'top_side', 'lost_hard_cooling')
        rds = fields['rds_on']
        require(rds['operator'] == '<=' and rds['value_type'] == 'max' and convert(rds['value'],rds['unit'],'ohm') == Decimal('0.066'), 'wrong_resistance_semantics')
        require(rds['conditions'] == {'tj_deg_c':25.0,'ig_a':.026,'id_a':7.9}, 'changed_test_conditions')
    if cid == 'S03':
        require(set(fields) == {'device_vds_rating_min_v'} and len(constraints) == 1, 'preference_became_hard')
        require({'top_side','conduction'} <= set(request['soft_preferences']), 'lost_soft_preference')
    if cid in {'S04','S07'}:
        require(result['status'] == 'no_feasible_candidate', 'wrong_no_solution_status')
        if cid == 'S04':
            require(ctx['bus_voltage_v'] == 800 and constraints == [], 'changed_continuous_bus_request')
        else:
            require(len(constraints) == 1, 'extra_hard_constraint')
        for device in devices:
            rejects = [g for g in result['gate_results'] if g['device_id'] == device and g['status'] == 'reject']
            require(bool(rejects), 'missing_voltage_rejection')
            facts = {c['record']['parameter_id']: c['record'] for c in result['claims'] if c['claim_type'] == 'fact'}
            require(any(facts[p]['rating_kind'] == 'continuous' for g in rejects for p in g['parameter_ids'] if p in facts), 'wrong_voltage_evidence_kind')


def checked_live(root, execution):
    require(execution['status'] == 'verified', 'agent_'+execution['status']+':'+execution.get('reason_code',execution.get('error_type','')))
    require(1 <= execution['model_requests'] <= 8 and 1 <= execution['tool_attempts'] <= 12, 'budget_violation')
    trace = [json.loads(line) for line in (root/'outputs/runs'/execution['run_id']/'trace.jsonl').read_text().splitlines()]
    require(bool(trace) and trace[-1]['actor'] == 'controller' and trace[-1]['tool'] == 'verify_recommendation', 'missing_final_controller_verification')
    allowed = {'query_devices','retrieve_evidence','compare_devices','verify_recommendation'}
    require({e['tool'] for e in trace} <= allowed, 'unauthorized_tool')
    require({e['tool'] for e in trace if e['actor'] == 'model'} == allowed, 'incomplete_four_tool_trace')
    require(sum(e['tool'] == 'retrieve_evidence' for e in trace) <= 3, 'retrieval_budget_violation')
    return verified_run(root, execution)


def run_live_case(root, case, prior, live, artifact):
    texts = case.get('turns') or [case['input_text']]
    require(not prior or len(prior) == len(texts), 'wrong_reused_turn_count')
    executions = []; bundles = []; session = None
    for i, text in enumerate(texts):
        if prior:
            path = root/'outputs/runs'/prior[i]
            execution = json.loads((path/'execution.json').read_text())
            saved = json.loads((path/'request.json').read_text())
            require(saved['latest_user_input'] == text and saved['user_turns'] == texts[:i+1], 'reused_input_mismatch')
        else:
            require(live, 'live_not_enabled')
            execution = ask(text, session_id=session, root=root)
        executions.append(execution)
        # 即使随后断言失败也保存真实调用定位，不掩盖失败。
        save(artifact/'executions.json', executions)
        if session is not None:
            require(execution['session_id'] == session, 'session_changed')
        session = execution['session_id']
        if case['id'] == 'S06' and i == 0:
            require(execution['status'] == 'needs_clarification' and execution['tool_attempts'] == 0, 'missing_clarification')
            require(execution['requirements']['hard_constraints'] == [] and execution['requirements']['operating_context']['bus_voltage_v'] is None, 'invented_first_turn_context')
            bundles.append(None)
        else:
            bundle = checked_live(root, execution)
            save(artifact/f'turn_{i+1}.json', bundle)
            (artifact/f'turn_{i+1}.md').write_text(bundle['report'], encoding='utf-8')
            bundles.append(bundle)
    if case['id'] == 'S06':
        require(len({e['request_version'] for e in executions}) == 3, 'old_requirement_version_reused')
        for i, key in [(1,'second_candidate_ids'),(2,'third_candidate_ids')]:
            result = bundles[i]['result']; req = executions[i]['requirements']
            require(sorted(result['candidates']) == sorted(case['expected'][key]), 'wrong_conversation_candidates')
            fields = {c['field']:c for c in req['hard_constraints']}
            require(req['operating_context']['bus_voltage_v'] == 400 and req['operating_context']['switching_frequency_hz'] is None and req['operating_context']['actual_current_a'] is None, 'conversation_context_changed')
            require(fields['device_vds_rating_min_v']['value'] == 650 and 'conduction' in req['soft_preferences'], 'lost_preserved_requirement')
            require(set(fields) == ({'device_vds_rating_min_v','cooling_type'} if i == 1 else {'device_vds_rating_min_v'}), 'incorrect_cooling_update')
    elif case['id'] == 'S09':
        result = bundles[0]['result']; question = executions[0]['requirements']; comparison = result['comparison']
        require(result['status'] == 'fact_checked' and result['candidates'] == [], 'wrong_fact_mode')
        require(question['value_type'] == 'typ' and question['conditions'] == {'tj_deg_c':25.0,'ig_a':.026,'id_a':7.9}, 'wrong_fact_conditions')
        require(convert(question['claimed_value'],question['claimed_unit'],'mohm') == 56 and convert(question['threshold_value'],question['threshold_unit'],'mohm') == 55.5 and question['comparison_operator'] == '>', 'changed_user_claim_or_threshold')
        require(comparison['parameter_id'] == case['expected']['parameter_id'] and comparison['actual_value'] == '0.055', 'wrong_fact_value')
        require(comparison['claimed_value_conflict'] is True and comparison['threshold_result'] is False, 'accepted_false_memory')
        require(set(case['expected']['required_evidence_ids']) <= {e['evidence_id'] for e in result['evidence']}, 'wrong_fact_source')
    else:
        check_selection(case, executions[0], bundles[0]['result'])
    return {'run_ids':[e['run_id'] for e in executions], 'execution_mode':'reused_live' if prior else 'fresh_live'}


def fixture_checks(root, artifact, nodes):
    report = artifact/'fixture_results.xml'
    env = {**os.environ, 'GANSELECT_RUN_LIVE':'0', 'LC_ALL':'en_US.UTF-8'}
    with (artifact/'fixture_pytest.txt').open('w') as output:
        completed = subprocess.run([sys.executable,'-m','pytest',*nodes,'-q',f'--junitxml={report}'],cwd=root,env=env,stdout=output,stderr=subprocess.STDOUT)
    require(completed.returncode == 0, 'fixture_tests_failed')
    tests = list(ET.parse(report).getroot().iter('testcase'))
    require(bool(tests) and not any(t.find('skipped') is not None for t in tests), 'fixture_tests_missing_or_skipped')
    return {'tests_passed':len(tests), 'nodes':nodes, 'synthetic_faults_or_parameters':True}


def run_local_case(repo, case, artifact):
    cid = case['id']; details = {}
    if cid == 'S01':
        results = []
        for expected in case['expected']['records']:
            p = repo.parameter(expected['record']['parameter_id'])
            require(p.model_dump(mode='json') == expected['record'], 'fact_record_mismatch')
            found = retrieve_evidence(repo, RetrievalRequest(query=p.name, device_id=p.device_id, parameter_id=p.parameter_id, source_type='datasheet'))
            e = next(e for e in found['evidence'] if e['evidence_id'] == p.evidence_id)
            require(all(e[k] == expected[k] for k in ['document_id','revision','pdf_page']), 'fact_provenance_mismatch')
            results.append({'record':p.model_dump(mode='json'),'retrieval':found})
        details['facts'] = results
    elif cid == 'S05':
        records = [repo.parameter(p) for p in case['expected']['parameter_ids']]
        comparison = compare_records(records)
        require(comparison['status'] == case['expected']['status'] and comparison['differences'] == case['expected']['differences'] and comparison['lower_device_ids'] == [], 'incompatible_records_ranked')
        details.update(records=[p.model_dump(mode='json') for p in records], comparison=comparison, evidence=repo.evidence_bundle(comparison['evidence_ids']))
        details['synthetic_checks'] = fixture_checks(repo.root, artifact, ['tests/unit/test_compare.py','tests/unit/test_gates.py::test_missing_max_never_uses_typical'])
    elif cid == 'S08':
        details['synthetic_checks'] = fixture_checks(repo.root, artifact, ['tests/integration/test_verifier.py::test_fault_blocked','tests/integration/test_agent_boundaries.py::test_missing_necessary_evidence_stops_after_two_retries'])
    elif cid == 'S10':
        # 明示为人工构造的冻结功能输入，不冒充新的模型解析。
        request = Requirement.model_validate({'raw_text':case['input_text'], 'input_source':'manual',
            'hard_constraints':[{'constraint_id':'actual_current','field':'actual_current_a','operator':'>=','value':10,'unit':'A','source_span':'实际连续承载 10 A'}],
            'operating_context':{'bus_voltage_v':400,'actual_current_a':10}, 'soft_preferences':[]})
        result = compute_result(repo,request)
        require(result['candidates'] == [] and sorted(result['unresolved']) == sorted(case['expected']['unresolved_ids']), 'actual_current_accepted_as_rating')
        actual = [g for g in result['gate_results'] if g['constraint_id'] == 'actual_current']
        require(len(actual) == 6 and all(g['status'] == 'unknown' and g['reason_code'] == case['expected']['actual_current_reason'] for g in actual), 'missing_thermal_waveform_unknown')
        scoped = [g for g in result['gate_results'] if g['gate_id'] == 'gate_2']
        require(len(scoped) == 6 and all(g['status'] == 'unknown' and g['warnings'] and g['evidence_ids'] for g in scoped), 'missing_scoped_derating_warning')
        details['verified'] = verify_recommendation(repo,request,result)
        details['synthetic_checks'] = fixture_checks(repo.root, artifact, ['tests/unit/test_gates.py::test_g5_g6','tests/unit/test_gates.py::test_g7_g8'])
        details['coverage_limitations'] = case['coverage_limitations']
    else:
        raise ValueError('unsupported_local_case')
    save(artifact/'details.json',details)
    return {'execution_mode':case['mode'], 'details_file':'details.json', 'coverage_limitations':case.get('coverage_limitations',[])}


def run_smoke(root, cases_path, live=False, reuse_path=None, case_ids=None):
    repo = Repository(root)
    cases = yaml.safe_load(cases_path.read_text(encoding='utf-8'))['cases']
    preflight(cases,repo)
    reuse = json.loads(reuse_path.read_text()) if reuse_path else {}
    if case_ids:
        require(set(case_ids) <= {c['id'] for c in cases}, 'unknown_case_id')
        cases = [c for c in cases if c['id'] in case_ids]
    run_id = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_smoke_'+uuid4().hex[:8]
    output = root/'outputs/runs'/run_id; output.mkdir(parents=True)
    summary = {'run_id':run_id,'source_fingerprint':repo.source_fingerprint,'corpus_fingerprint':repo.corpus_fingerprint,
               'cases_digest':digest(cases),'runner_code_digest':digest(Path(__file__).read_text(encoding='utf-8')),
               'live_enabled':live,'human_review_status':'pending','cases':[], 'status':'running'}
    save(output/'frozen_cases.json',cases)
    for case in cases:
        artifact = output/case['id']; artifact.mkdir()
        row = {'id':case['id'],'status':'running','oracle_reviewer':case['reviewer'],'oracle_reviewed_at':case['reviewed_at']}
        try:
            if case['mode'] == 'live' and not live and not reuse.get(case['id']):
                row.update(status='not_run',reason='live_not_enabled')
            else:
                details = run_live_case(root,case,reuse.get(case['id'],[]),live,artifact) if case['mode'] == 'live' else run_local_case(repo,case,artifact)
                row.update(status='passed',**details)
        except Exception as error:
            row.update(status='failed',error_type=type(error).__name__,reason=str(error) if isinstance(error,ValueError) else type(error).__name__)
        summary['cases'].append(row); save(output/'summary.json',summary)
        print(case['id'],row['status'],row.get('reason',''),flush=True)
    # 已有真实AN调用可复用；没有记录则不声明最终验收完整。
    an_ids = reuse.get('application_note',[])
    summary['application_note'] = {'status':'not_run'}
    if an_ids or (live and len(cases) == 10):
        try:
            if an_ids:
                execution = json.loads((root/'outputs/runs'/an_ids[0]/'execution.json').read_text())
            else:
                feasible = next(c for c in cases if c['id'] == 'S02')
                execution = ask(feasible['input_text']+'解释高频选型为什么关注 Qg 或 Qoss。',root=root)
            save(output/'application_note_execution.json',execution)
            bundle = checked_live(root,execution)
            require(bool(bundle['result']['explanation']['claims']), 'missing_real_application_note_claims')
            save(output/'application_note.json',bundle)
            summary['application_note'] = {'status':'passed','run_id':execution['run_id'],'execution_mode':'reused_live' if an_ids else 'fresh_live'}
        except Exception as error:
            summary['application_note'] = {'status':'failed','error_type':type(error).__name__}
    repo.refresh()
    summary['source_unchanged'] = repo.source_fingerprint == summary['source_fingerprint']
    summary['status'] = 'passed' if len(cases) == 10 and all(r['status'] == 'passed' for r in summary['cases']) and summary['source_unchanged'] and summary['application_note']['status'] == 'passed' else 'incomplete'
    save(output/'summary.json',summary)
    return {'output_path':str(output), **summary}

"""单参数来源冲突核对；不把事实问答伪装成整机选型。"""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ganselect.repository import digest, canonical
from ganselect.rules import matches_conditions
from ganselect.units import PARAMETER_UNITS, convert


class FactQuestion(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    request_kind: Literal['fact_check']
    raw_text: str=Field(min_length=1)
    corpus_scope: Literal['gan','sic'] | None = None
    device_id: str
    parameter_name: Literal['rds_on','qg','qoss','vds','voltage_class','vds_breakdown','vds_blocking','vgs','id','tj','rth_jc','rth_ja']
    value_type: Literal['min','typ','max','nominal'] | None = None
    rating_kind: Literal['continuous','pulsed','transient','recommended','not_applicable'] | None = None
    conditions: dict[str,float|str|None]=Field(default_factory=dict)
    parameter_source_span: str=Field(min_length=1)
    claimed_value: float | None = None
    claimed_unit: str | None = None
    claimed_source_span: str | None = None
    threshold_value: float | None = None
    threshold_unit: str | None = None
    threshold_source_span: str | None = None
    comparison_operator: Literal['>','>=','<','<=','=='] | None = None

    @model_validator(mode='after')
    def validate_question(self):
        from ganselect.corpus_scope import resolve_scope
        self.corpus_scope = resolve_scope(self.raw_text, self.corpus_scope)
        if self.parameter_source_span not in self.raw_text or self.device_id not in self.raw_text:
            raise ValueError('fact_question_source_mismatch')
        for prefix in ('claimed','threshold'):
            value=getattr(self,prefix+'_value');unit=getattr(self,prefix+'_unit');span=getattr(self,prefix+'_source_span')
            if value is None:
                if unit is not None or span is not None: raise ValueError('partial_fact_question')
            else:
                if not unit or not span or span not in self.raw_text: raise ValueError('fact_question_source_mismatch')
                convert(value,unit,PARAMETER_UNITS[self.parameter_name])
        if (self.threshold_value is None)!=(self.comparison_operator is None):
            raise ValueError('partial_threshold')
        return self


def query_fact(repo,question):
    if question.corpus_scope != getattr(repo, 'corpus_scope', 'gan'):
        raise ValueError('corpus_scope_mismatch')
    device=next((d for d in repo.devices if d.device_id==question.device_id),None)
    records=[] if device is None else [p for p in device.parameters if p.name==question.parameter_name
        and (question.value_type is None or p.value_type==question.value_type)
        and (question.rating_kind is None or p.rating_kind==question.rating_kind)
        and matches_conditions(p,question.conditions)]
    return {'status':'unknown_device' if device is None else ('fact_found' if records else 'missing_record_or_conditions'),
            'candidates':[],'parameter_ids':[p.parameter_id for p in records],'records':[p.model_dump(mode='json') for p in records]}


def compute_fact_result(repo,question):
    question=FactQuestion.model_validate(question.model_dump())
    repo.refresh()
    found=query_fact(repo,question)
    comparison={'status':'unknown','reason':'missing_or_ambiguous_record','threshold_result':None,'claimed_value_conflict':None}
    claims=[]
    evidence_ids=sorted({p['evidence_id'] for p in found['records']})
    for p in found['records']:
        claims.append({'claim_id':'fact.'+p['parameter_id'],'claim_type':'fact','parameter_id':p['parameter_id'],'record':p,'evidence_ids':[p['evidence_id']]})
    if len(found['records'])==1 and found['records'][0]['value'] is not None:
        p=found['records'][0];target=PARAMETER_UNITS[p['name']]
        actual=convert(p['value'],p['unit'],target)
        comparison.update(status='checked',reason='approved_datasheet_record',parameter_id=p['parameter_id'],actual_value=str(actual),normalized_unit=target)
        if question.claimed_value is not None:
            comparison['claimed_value_conflict']=actual!=convert(question.claimed_value,question.claimed_unit,target)
        if question.threshold_value is not None:
            threshold=convert(question.threshold_value,question.threshold_unit,target)
            comparison['threshold_result']={'>':actual>threshold,'>=':actual>=threshold,'<':actual<threshold,'<=':actual<=threshold,'==':actual==threshold}[question.comparison_operator]
            comparison['threshold_value']=str(threshold)
            comparison['operator']=question.comparison_operator
        claims.append({'claim_id':'comparison.'+p['parameter_id'],'claim_type':'fact_check','parameter_id':p['parameter_id'],'evidence_ids':[p['evidence_id']],'derivation':comparison})
    return {'request_kind':'fact_check','request_version':digest(question.model_dump(mode='json')),'question':question.model_dump(mode='json'),
            'corpus_scope':question.corpus_scope,
            'status':'fact_checked' if comparison['status']=='checked' else 'insufficient_information','candidates':[],
            'corpus_fingerprint':repo.corpus_fingerprint,'source_fingerprint':repo.source_fingerprint,
            'claims':claims,'comparison':comparison,'evidence':repo.evidence_bundle(evidence_ids),
            'warnings':['仅核对指定资料参数及所列条件，不构成器件选型或实际设计保证。']}


def verify_fact(repo,question,proposed):
    expected=compute_fact_result(repo,question)
    if proposed.get('request_version')!=expected['request_version']: raise ValueError('request_version_mismatch')
    if canonical(proposed)!=canonical(expected): raise ValueError('fact_verification_mismatch')
    return {'status':'verified','verified_digest':digest(expected),'result':expected}


def render_fact_report(repo,question,proposed):
    result=verify_fact(repo,question,proposed)['result'];c=result['comparison']
    lines=['# 参数事实核对', '', question.raw_text, '', '资料范围：'+result['corpus_scope'], '资料核对状态：'+result['status'],'']
    for claim in result['claims']:
        if claim['claim_type']=='fact':
            p=claim['record']
            lines += [f"{p['device_id']} / {p['name']}：{p['value']} {p['unit']}，{p['value_type']}；原文数值：{p['original_value_text']}。",'条件：'+canonical(p['conditions']),'证据：'+p['evidence_id'],'']
    if c['claimed_value_conflict'] is not None:
        lines += ['用户声称值与批准资料'+('不一致；采用资料值，未修改事实库。' if c['claimed_value_conflict'] else '一致。'),'']
    if c['threshold_result'] is not None:
        lines += [f"判断“资料值 {question.comparison_operator} {question.threshold_value} {question.threshold_unit}”：{'成立' if c['threshold_result'] else '不成立'}。",'']
    lines += result['warnings']+['','## 原文证据','']
    for e in result['evidence']:
        lines += [f"{e['evidence_id']}；{e['title']}；revision {e['revision']}；PDF物理第{e['pdf_page']}页。",f"固定文件：`{e['local_path']}`；SHA-256：`{e['sha256']}`。",'',*('> '+s for s in e['quote'].splitlines()),'']
    lines += ['语料/实现指纹：'+result['corpus_fingerprint'],'需求版本：'+result['request_version'],'']
    return '\n'.join(lines)

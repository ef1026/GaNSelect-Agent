"""四工具的受限控制器；需求来自当前解析，不允许工具改写。"""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field

from ganselect.pipeline import compute_result
from ganselect.repository import Repository, digest
from ganselect.retrieval import RetrievalRequest, retrieve_evidence as retrieve
from ganselect.rules import query_devices as query
from ganselect.schemas import Requirement
from ganselect.fact_check import FactQuestion, query_fact, compute_fact_result, verify_fact
from ganselect.verifier import verify_recommendation as verify


class ToolInput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_version: str


class RetrieveInput(ToolInput):
    retrieval: RetrievalRequest


class CompareInput(ToolInput):
    device_ids: list[str] | None = None


class VerifyInput(ToolInput):
    claim_ids: list[str] | None = None


ToolName = Literal['query_devices','retrieve_evidence','compare_devices','verify_recommendation']


class ToolOutput(BaseModel):
    model_config=ConfigDict(extra='forbid')
    request_version: str
    status: Literal['ok','verified','error']
    candidate_ids: list[str]=Field(default_factory=list)
    evidence_ids: list[str]=Field(default_factory=list)
    claim_ids: list[str]=Field(default_factory=list)
    details: dict=Field(default_factory=dict)
    remaining_steps: list[ToolName]=Field(default_factory=list)
    next_tool: ToolName | None = None
    available_source_types: list[Literal['datasheet','application_note','selection_guide']]=Field(default_factory=list)
    retrieval_suggestions: list[RetrievalRequest]=Field(default_factory=list)


INPUT_MODELS={'query_devices':ToolInput,'retrieve_evidence':RetrieveInput,
              'compare_devices':CompareInput,'verify_recommendation':VerifyInput}
DESCRIPTIONS={
    'query_devices':'对当前需求执行全部器件Gate1–3，返回候选、拒绝和未知；必须首先调用。',
    'retrieve_evidence':'查询批准的本地证据；解释性问题使用application_note；不得搜索互联网。',
    'compare_devices':'比较当前完整候选集合，明确条件与不可比项；先query。',
    'verify_recommendation':'对当前需求重算并核验全部必要结论；query、retrieve、compare完成后调用。'}


class ControlledStop(Exception):
    pass


class ToolController:
    def __init__(self,repo: Repository,request: Requirement | FactQuestion):
        self.repo=repo
        self.request=type(request).model_validate(request.model_dump())
        if self.request.corpus_scope != getattr(repo,'corpus_scope','gan'):
            raise ValueError('corpus_scope_mismatch')
        self.request_version=digest(self.request.model_dump(mode='json'))
        self.corpus_fingerprint=repo.corpus_fingerprint
        self.trace=[]
        self.tool_attempts=0
        self.requested_tool_calls=0
        self.query_result=None
        self.retrieved=False
        self.compared=False
        self.verified=None
        self.explanation_query=None
        self.retrieval_count=0
        self.retrieval_results=[]
        self.seen=set()

    def compute(self):
        return compute_fact_result(self.repo,self.request) if isinstance(self.request,FactQuestion) else compute_result(self.repo,self.request,self.explanation_query)

    def verify(self,data):
        return verify_fact(self.repo,self.request,data) if isinstance(self.request,FactQuestion) else verify(self.repo,self.request,data)

    def with_progress(self,result: ToolOutput) -> ToolOutput:
        steps=[('query_devices',self.query_result is not None),('retrieve_evidence',self.retrieved),
               ('compare_devices',self.compared),('verify_recommendation',self.verified is not None)]
        result.remaining_steps=[name for name,done in steps if not done]
        result.next_tool=result.remaining_steps[0] if result.remaining_steps else None
        result.available_source_types=sorted({d['source_type'] for d in self.repo.documents.values() if d['review_status']=='approved'})
        if self.query_result is not None:
            # 始终是完整候选集合；错误或检索的空返回不代表候选消失。
            result.candidate_ids=list(self.query_result['candidates'])
            parameter_ids=list(self.query_result.get('parameter_ids',[]))
            for row in self.query_result.get('gate_results',[]):
                parameter_ids.extend(row['parameter_ids'])
            if parameter_ids and 'datasheet' in result.available_source_types:
                # 只建议一次代表性精确检索；不编造ID，不要求逐器件补检。
                p=self.repo.parameter(parameter_ids[0])
                result.retrieval_suggestions=[RetrievalRequest(query=f'{p.device_id} {p.name}',
                    device_id=p.device_id,parameter_id=p.parameter_id,source_type='datasheet')]
        return result

    def reserve_batch(self,count: int):
        self.requested_tool_calls+=count
        # 留一个位置给控制器强制最终核验。
        if self.tool_attempts+count>11:
            raise ControlledStop('tool_budget_exceeded')
        self.tool_attempts+=count

    def dispatch(self,name: str,arguments,call_id: str) -> ToolOutput:
        event={'actor':'model','tool':name,'call_id':call_id,'arguments':arguments}
        self.trace.append(event)
        try:
            if name not in INPUT_MODELS:
                raise ControlledStop('tool_not_allowed')
            if name=='retrieve_evidence':
                self.retrieved=False  # 本次冲突不能沿用先前检索完成状态。
                if self.retrieval_count>=3:  # 首次检索 + 最多两轮补检，错误也计入。
                    raise ControlledStop('retrieval_retry_limit')
                self.retrieval_count+=1
            args=INPUT_MODELS[name].model_validate(arguments)
            if args.request_version!=self.request_version:
                raise ControlledStop('request_version_mismatch')
            self.repo.refresh()
            if self.repo.corpus_fingerprint!=self.corpus_fingerprint:
                raise ControlledStop('corpus_changed')
            if self.verified is not None:
                raise ControlledStop('already_verified')
            call_key=digest({'tool':name,'arguments':args.model_dump()})
            if call_key in self.seen:
                raise ControlledStop('no_progress_repeated_tool_call')
            if name=='query_devices':
                self.query_result=query_fact(self.repo,self.request) if isinstance(self.request,FactQuestion) else query(self.repo.devices,self.request)
                result=ToolOutput(request_version=self.request_version,status='ok',candidate_ids=self.query_result['candidates'],details=self.query_result)
            else:
                if self.query_result is None:
                    raise ValueError('query_required')
                if name=='retrieve_evidence':
                    data=retrieve(self.repo,args.retrieval)
                    self.retrieval_results.append(data)
                    if data['status'] not in {'found','no_results'}:
                        raise ValueError(data['status'])
                    self.retrieved=True
                    if args.retrieval.source_type=='application_note' and data['general_claim_ids']:
                        self.explanation_query=args.retrieval.query
                    result=ToolOutput(request_version=self.request_version,status='ok',evidence_ids=[e['evidence_id'] for e in data['evidence']],claim_ids=data['general_claim_ids'],
                        details={'status':data['status'],'route':data['route'],'hits':[{'document_id':h['document_id'],'pdf_page':h['pdf_page'],'revision':h['revision'],'text':h.get('quote',h.get('text',''))[:1400]} for h in data['hits']]})
                elif name=='compare_devices':
                    if args.device_ids is not None and sorted(args.device_ids)!=self.query_result['candidates']:
                        raise ValueError('candidate_membership_mismatch')
                    data=self.compute()
                    self.compared=True
                    result=ToolOutput(request_version=self.request_version,status='ok',candidate_ids=data['candidates'],claim_ids=[c['claim_id'] for c in data['claims']],details={'comparison':data['comparison']})
                else:
                    if not self.retrieved or not self.compared:
                        raise ValueError('retrieve_and_compare_required')
                    data=self.compute()
                    if args.claim_ids is not None and not set(args.claim_ids)<={c['claim_id'] for c in data['claims']}:
                        raise ControlledStop('unregistered_claim_id')
                    self.verified=self.verify(data)
                    result=ToolOutput(request_version=self.request_version,status='verified',candidate_ids=data['candidates'],claim_ids=[c['claim_id'] for c in data['claims']],details={'verified_digest':self.verified['verified_digest']})
            self.seen.add(call_key)
            result=self.with_progress(result)
            event['result']=result.model_dump(mode='json')
            return result
        except ControlledStop as error:
            event['error_code']=str(error)
            raise
        except ValueError as error:
            # Pydantic异常文本可能含模型原始字符串，只保留类型和有限规则错误。
            code=str(error) if type(error) is ValueError else 'invalid_tool_arguments'
            event['error_code']=code
            if name=='retrieve_evidence' and self.retrieval_count>=3:
                event['stop_reason']='retrieval_retry_limit'
                raise ControlledStop('retrieval_retry_limit') from None
            result=self.with_progress(ToolOutput(request_version=self.request_version,status='error',details={'error_code':code}))
            event['result']=result.model_dump(mode='json')
            return result

    def finish(self):
        if self.verified is None:
            raise ControlledStop('verification_required')
        if self.tool_attempts>=12:
            raise ControlledStop('tool_budget_exceeded')
        self.tool_attempts+=1
        checked=self.verify(self.verified['result'])
        self.trace.append({'actor':'controller','tool':'verify_recommendation','request_version':self.request_version,'verified_digest':checked['verified_digest'],'status':'verified'})
        return checked

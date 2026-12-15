"""真实需求解析与单Agent四工具控制循环；工程裁决由Python执行。"""
import asyncio
from datetime import datetime, timezone
from importlib.metadata import version
import json
import httpx
import os
from pathlib import Path
from uuid import uuid4
from typing import Literal

from dotenv import dotenv_values
from openai import AsyncOpenAI
from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import Agent, ModelRetry
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import UsageLimits, RunUsage
from pydantic_ai.exceptions import UsageLimitExceeded, UnexpectedModelBehavior
import yaml

from ganselect.ingest import project_root
from ganselect.corpus_scope import resolve_scope
from ganselect.repository import digest
from ganselect.rules import gate_zero
from ganselect.schemas import Requirement
from ganselect.fact_check import FactQuestion
from ganselect.requirement_guard import RequirementSourceError, validate_requirement_source, validate_fact_source


class ModelConfig(BaseModel):
    model_config = ConfigDict(extra='forbid')
    provider: str
    base_url: str
    model: str
    parser_request_limit: int = Field(ge=1,le=8)
    parser_retries: int = Field(ge=0,le=2)
    timeout_seconds: float = Field(gt=0,le=120)
    max_output_tokens: int = Field(gt=0)
    thinking_mode: Literal['enabled','disabled'] | None = None


def request_settings(config: ModelConfig) -> dict:
    settings = {'max_tokens':config.max_output_tokens}
    if config.thinking_mode is not None:
        settings['extra_body'] = {'thinking':{'type':config.thinking_mode}}
    return settings


def load_model_config(root: Path):
    config = yaml.safe_load((root/'configs/app.yaml').read_text(encoding='utf-8'))
    local = dotenv_values(root/'.env')
    for field, name in [('model','GANSELECT_MODEL'),('base_url','GANSELECT_BASE_URL')]:
        value=os.environ.get(name) or local.get(name)
        if value: config[field]=value
    key=os.environ.get('GANSELECT_API_KEY') or local.get('GANSELECT_API_KEY')
    parsed=ModelConfig.model_validate(config)
    if not parsed.base_url.startswith('https://'):
        raise ValueError('模型服务必须使用HTTPS')
    if not key:
        raise ValueError('missing_api_key：请在本地.env配置GANSELECT_API_KEY')
    return parsed,key


def validate_model_requirement(output: Requirement, raw_text: str, corpus_scope=None) -> Requirement:
    if output.raw_text != raw_text:
        raise ValueError('raw_text_mismatch')
    data=output.model_dump(mode='json')
    data['input_source']='model'  # Python强制检查原文片段，不信任模型设置manual。
    requirement=Requirement.model_validate(data)
    if requirement.corpus_scope != resolve_scope(raw_text, corpus_scope):
        raise RequirementSourceError('corpus_scope_mismatch', 'corpus_scope', raw_text)
    validate_requirement_source(requirement)
    return requirement


def validate_model_output(output: Requirement | FactQuestion, raw_text: str, corpus_scope=None):
    if isinstance(output,FactQuestion):
        if output.raw_text!=raw_text: raise ValueError('raw_text_mismatch')
        question=FactQuestion.model_validate(output.model_dump())
        if question.corpus_scope != resolve_scope(raw_text, corpus_scope):
            raise RequirementSourceError('corpus_scope_mismatch', 'corpus_scope', raw_text)
        validate_fact_source(question)
        return question
    return validate_model_requirement(output,raw_text,corpus_scope)


async def _parse(text, config, key, prompt, usage, attempts):
    async def count_request(request):
        if attempts['count'] >= config.parser_request_limit:
            raise UsageLimitExceeded('parser_request_attempt_limit')
        attempts.pop('source_issues',None)
        attempts['count'] += 1
    async with httpx.AsyncClient(timeout=config.timeout_seconds, event_hooks={'request':[count_request]}) as transport, AsyncOpenAI(base_url=config.base_url, api_key=key, timeout=config.timeout_seconds, max_retries=0, http_client=transport) as client:
        model=OpenAIChatModel(config.model,provider=OpenAIProvider(openai_client=client))
        agent=Agent(model,output_type=Requirement | FactQuestion,instructions=prompt,retries=config.parser_retries,
                    model_settings=request_settings(config))
        @agent.output_validator
        def validate(output: Requirement | FactQuestion):
            try:
                return validate_model_output(output,text,attempts.get('corpus_scope'))
            except RequirementSourceError as error:
                attempts['source_issues']=error.issues
                raise ModelRetry(str(error)+'；请逐项保留有效原文硬约束，核对字段、数值、单位、值类型和工况；不得删除未知条件或沿用已取消条件。') from None
            except ValueError:
                raise ModelRetry('raw_text必须原样保存，且每个source_span必须是用户原文的连续片段；不要将input_source设为manual。') from None
        result=await agent.run(text,usage_limits=UsageLimits(request_limit=config.parser_request_limit),usage=usage)
        return result


def scope_clarification(root, text, error, kind, session_id=None):
    """在模型调用和会话写入前拒绝范围冲突，保留可检查的零调用记录。"""
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_'+kind+'_'+uuid4().hex[:8]
    output=root/'outputs/runs'/run_id
    output.mkdir(parents=True)
    record={'run_id':run_id, 'session_id':session_id, 'raw_text':text, 'status':'needs_clarification',
            'reason_code':str(error), 'requirements':None, 'corpus_scope':None, 'model':'not_called',
            'clarification_questions':['请只选择一个资料范围（GaN或SiC），并使型号、需求文字与页面范围一致；更换器件家族请开启新会话。'],
            'model_requests':0, 'tool_attempts':0, 'business_tool_calls':0,
            'usage':{'model_requests':0}, 'output_path':str(output)}
    filename='parser_result.json' if kind=='parse' else 'execution.json'
    (output/filename).write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return record


def parse_requirements(text: str, root: Path | None = None, corpus_scope=None) -> dict:
    root=root or project_root()
    try:
        scope=resolve_scope(text,corpus_scope)
    except ValueError as error:
        return scope_clarification(root,text,error,'parse')
    config,key=load_model_config(root)
    prompt=(root/'src/ganselect/prompts/parse_requirements.md').read_text(encoding='utf-8')
    prompt+='\n本次用户选择/原文确定的资料范围为'+scope+'；输出corpus_scope必须与此一致，raw_text仍逐字保留。\n'
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_parse_'+uuid4().hex[:8]
    output=root/'outputs/runs'/run_id
    output.mkdir(parents=True)
    usage=RunUsage()
    attempts={"count":0, 'corpus_scope':scope}
    record={'run_id':run_id,'started_at':datetime.now(timezone.utc).isoformat(),'raw_text':text,
            'corpus_scope':scope,
            'config':config.model_dump(),'prompt_sha256':digest(prompt),'prompt_file':'src/ganselect/prompts/parse_requirements.md',
            'sdk_versions':{name:version(name) for name in ['pydantic-ai-slim','openai']},'business_tool_calls':0,
            'source_guard_sha256':digest(Path(__file__).with_name('requirement_guard.py').read_text(encoding='utf-8'))}
    try:
        result=asyncio.run(_parse(text,config,key,prompt,usage,attempts))
        requirement=validate_model_output(result.output,text,scope)
        questions=[] if isinstance(requirement,FactQuestion) else gate_zero(requirement)
        record.update(status='needs_clarification' if questions else 'parsed', requirements=requirement.model_dump(mode='json'),
                      clarification_questions=questions, returned_model=result.response.model_name,
                      source_validation={'status':'passed','scope':'explicit_supported_expressions',
                          'checks':validate_fact_source(requirement) if isinstance(requirement,FactQuestion) else validate_requirement_source(requirement)})
    except Exception as error:
        # 不保存供应商原始报错正文、请求header或任意模型消息（可能包含敏感内容/思维内容）。
        chain=[]; status=None; current=error
        while current is not None and len(chain)<5:
            chain.append(type(current).__name__)
            code=getattr(current,'status_code',None)
            if isinstance(code,int): status=code
            current=current.__cause__
        issues=error.issues if isinstance(error,RequirementSourceError) else attempts.get('source_issues')
        if issues and isinstance(error,(RequirementSourceError,UnexpectedModelBehavior,UsageLimitExceeded)):
            record.update(status='needs_clarification',reason_code='requirement_source_unverified',requirements=None,
                source_validation={'status':'unverified','issues':issues},
                clarification_questions=['无法可靠核对原文要求，请明确参数、比较方向、数值、单位及工况，或重述该条件：'+issue['source_span'] for issue in issues])
        else:
            record.update(status='model_service_error',error_type=type(error).__name__,error_chain=chain,http_status=status)
    record['usage']={'model_requests':attempts['count'],'completed_model_requests':usage.requests,'input_tokens':usage.input_tokens or None,'output_tokens':usage.output_tokens or None, 'token_usage_note':'SDK未取得非零token计数时记为null，不代表免费或零消耗。'}
    record['completed_at']=datetime.now(timezone.utc).isoformat()
    record['output_path']=str(output)
    (output/'parser_result.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (output/'prompt.md').write_text(prompt,encoding='utf-8')
    return record


async def _run_tools(controller,config,key,prompt,attempts):
    from pydantic_ai.messages import ModelRequest, SystemPromptPart, UserPromptPart, ToolCallPart, ToolReturnPart
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.tools import ToolDefinition
    from ganselect.tools import INPUT_MODELS, DESCRIPTIONS, ToolOutput, ControlledStop
    async def count_request(request):
        if attempts['count']>=8:
            raise ControlledStop('model_budget_exceeded')
        attempts['count']+=1
    definitions=[ToolDefinition(name=name,parameters_json_schema=model.model_json_schema(),description=DESCRIPTIONS[name],return_schema=ToolOutput.model_json_schema()) for name,model in INPUT_MODELS.items()]
    messages=[ModelRequest(parts=[SystemPromptPart(prompt),UserPromptPart(json.dumps({'request_version':controller.request_version,'requirements':controller.request.model_dump(mode='json')},ensure_ascii=False))])]
    async with httpx.AsyncClient(timeout=config.timeout_seconds,event_hooks={'request':[count_request]}) as transport, AsyncOpenAI(base_url=config.base_url,api_key=key,timeout=config.timeout_seconds,max_retries=0,http_client=transport) as client:
        model=OpenAIChatModel(config.model,provider=OpenAIProvider(openai_client=client))
        while controller.verified is None:
            if attempts['count']>=8:
                raise ControlledStop('model_budget_exceeded')
            response=await model.request(messages,{**request_settings(config),'parallel_tool_calls':False},ModelRequestParameters(function_tools=definitions))
            calls=[part for part in response.parts if isinstance(part,ToolCallPart)]
            if not calls:
                raise ControlledStop('model_ended_without_verification')
            controller.reserve_batch(len(calls))
            returns=[]
            for call in calls:
                try:
                    arguments=call.args_as_dict()
                except (ValueError,TypeError):
                    arguments=None
                result=controller.dispatch(call.tool_name,arguments,call.tool_call_id)
                returns.append(ToolReturnPart(call.tool_name,result.model_dump(mode='json'),call.tool_call_id))
            # 完整响应仅留在内存供协议续行；不序列化模型思维或自由生成文字。
            messages.extend([response,ModelRequest(parts=returns)])


def ask(text: str, session_id: str | None = None, root: Path | None = None, corpus_scope=None) -> dict:
    import re
    from ganselect.repository import Repository
    from ganselect.tools import ToolController, ControlledStop
    from ganselect.report import render_report
    root=root or project_root()
    if session_id is not None and not re.fullmatch(r'[0-9a-f]{32}',session_id):
        raise ValueError('invalid_session_id')
    continuing=session_id is not None
    session_id=session_id or uuid4().hex
    session_path=root/'outputs/runs/sessions'/f'{session_id}.json'
    if continuing and not session_path.exists():
        raise ValueError("unknown_session_id")
    if session_path.exists():
        session=json.loads(session_path.read_text(encoding='utf-8'))
        turns=session['user_turns']
    else:
        turns=[]
        session={}
    try:
        scope=resolve_scope(text,corpus_scope)
        if continuing:
            locked=resolve_scope('\n'.join(turns),session.get('corpus_scope'))
            scope=resolve_scope(text,corpus_scope or locked)
            if scope != locked:
                raise ValueError('session_corpus_scope_mismatch')
    except ValueError as error:
        return scope_clarification(root,text,error,'agent',session_id if continuing else None)
    turns.append(text)
    combined=text if len(turns)==1 else '\n'.join(f'第{i}轮用户输入：{value}' for i,value in enumerate(turns,1))
    session_path.parent.mkdir(parents=True,exist_ok=True)
    session_path.write_text(json.dumps({'session_id':session_id,'user_turns':turns,'corpus_scope':scope},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    parsed=parse_requirements(combined,root,corpus_scope=scope)
    run_id=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')+'_agent_'+uuid4().hex[:8]
    output=root/'outputs/runs'/run_id
    output.mkdir(parents=True)
    record={'run_id':run_id,'session_id':session_id,'user_turn_count':len(turns),'parser_run_id':parsed['run_id'],'started_at':parsed['started_at'],
            'corpus_scope':scope,
            'config':parsed['config'], 'agent_code_sha256':digest([(root/'src/ganselect'/name).read_text(encoding='utf-8') for name in ['agent.py','tools.py','fact_check.py','requirement_guard.py']]),
            'model':parsed['config']['model'],'status':parsed['status'],'model_requests':parsed['usage']['model_requests'],'tool_attempts':0,'output_path':str(output)}
    controller=None
    attempts={'count':record['model_requests']}
    if parsed['status']=='model_service_error':
        record['error_type']=parsed['error_type']
    elif parsed['status']=='needs_clarification' and parsed.get('requirements') is None:
        record.update(requirements=None,reason_code=parsed['reason_code'],
                      clarification_questions=parsed['clarification_questions'],source_validation=parsed['source_validation'])
    else:
        request_data=parsed['requirements']
        request=FactQuestion.model_validate(request_data) if request_data.get('request_kind')=='fact_check' else Requirement.model_validate(request_data)
        record['requirements']=request.model_dump(mode='json')
        record['request_version']=digest(record['requirements'])
        if parsed['status']=='needs_clarification':
            record['clarification_questions']=parsed['clarification_questions']
        else:
            try:
                config,key=load_model_config(root)
                prompt=(root/'src/ganselect/prompts/selection_agent.md').read_text(encoding='utf-8')
                record['agent_prompt_sha256']=digest(prompt)
                (output/'prompt.md').write_text(prompt,encoding='utf-8')
                controller=ToolController(Repository(root,scope),request)
                asyncio.run(_run_tools(controller,config,key,prompt,attempts))
                verified=controller.finish()
                (output/'result.json').write_text(json.dumps(verified['result'],ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
                record.update(status='verified',selection_status=verified['result']['status'],candidates=verified['result']['candidates'],verified_digest=verified['verified_digest'])
                # 核验报告中的事实仍由同一个模板生成；执行方式记录在报告及execution.json。
                if isinstance(request,FactQuestion):
                    from ganselect.fact_check import render_fact_report
                    report=render_fact_report(controller.repo,request,verified['result'])
                else:
                    report=render_report(controller.repo,request,verified['result'])
                report=report.replace('# 资料筛选结果（离线确定性实验）','# 资料筛选结果（真实模型与四工具）',1).replace('未调用模型。','真实模型已解析需求并调用四工具，工程判断由Python执行。',1)
                report+=f'\n真实模型：`{config.model}`；会话：`{session_id}`；运行：`{run_id}`。\n调用统计与工具轨迹见同目录execution.json和trace.jsonl。\n'
                (output/'report.md').write_text(report,encoding='utf-8')
            except ControlledStop as error:
                record.update(status='execution_incomplete',reason_code=str(error))
            except Exception as error:
                record.update(status='execution_error',error_type=type(error).__name__)
    record['model_requests']=attempts['count']
    record['completed_at']=datetime.now(timezone.utc).isoformat()
    trace=[]
    if controller:
        record['tool_attempts']=controller.tool_attempts
        record['requested_tool_calls']=controller.requested_tool_calls
        trace=controller.trace
        if controller.retrieval_results:
            (output/'retrieval.json').write_text(json.dumps(controller.retrieval_results,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (output/'trace.jsonl').write_text(''.join(json.dumps(event,ensure_ascii=False)+'\n' for event in trace),encoding='utf-8')
    (output/'execution.json').write_text(json.dumps(record,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    (output/'request.json').write_text(json.dumps({'latest_user_input':text,'user_turns':turns,'requirements':record.get('requirements')},ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    return record

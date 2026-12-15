"""明确合成的模型协议响应；仅用于httpx.MockTransport。"""
import json


def tool_response(calls):
    return {'id':'SYNTHETIC_RESPONSE','object':'chat.completion','created':0,'model':'SYNTHETIC_TEST_MODEL',
        'choices':[{'index':0,'finish_reason':'tool_calls','message':{'role':'assistant','content':None,
        'tool_calls':[{'id':f'SYNTHETIC_CALL_{i}','type':'function','function':{'name':name,'arguments':json.dumps(args)}} for i,(name,args) in enumerate(calls)]}}],
        'usage':{'prompt_tokens':1,'completion_tokens':1,'total_tokens':2}}


def text_response(text):
    return {'id':'SYNTHETIC_RESPONSE','object':'chat.completion','created':0,'model':'SYNTHETIC_TEST_MODEL',
        'choices':[{'index':0,'finish_reason':'stop','message':{'role':'assistant','content':text}}]}

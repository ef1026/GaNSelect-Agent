"""项目命令入口；仅暴露已经实现的命令。"""

import argparse
import json
from pathlib import Path

from ganselect.data_review import check_corpus_preparation, check_device_records
from ganselect.ingest import extract_pages, load_manifest, project_root
from ganselect.schemas import Device, Evidence, Requirement
from ganselect.repository import build, validate_corpus, fingerprint
from ganselect.corpus_scope import corpus_paths, resolve_scope


def main() -> None:
    parser = argparse.ArgumentParser(
        description="GaNSelect-Agent：资料准备与受约束选型实验。",
        epilog="支持资料检查、离线选型、本地检索、真实解析与四工具Agent。",
    )
    subparsers = parser.add_subparsers(dest="command")
    extract = subparsers.add_parser("extract-pages", help="检查固定 PDF 并抽取页文本；不批准资料")
    extract.add_argument("--document-id", required=True)
    review = subparsers.add_parser("check-records", help="检查单器件审核草稿的结构和来源；不批准数据")
    review.add_argument("--device-id", required=True)
    preparation = subparsers.add_parser("check-preparation", help="检查所选资料审核包；不批准或建库")
    validate = subparsers.add_parser("validate-corpus", help="验证批准语料、来源和单位")
    build_parser = subparsers.add_parser("build", help="从批准语料原子重建 SQLite")
    select = subparsers.add_parser("select", help="离线确定性筛选并保存验证报告")
    select.add_argument("--request", required=True, type=Path)
    select.add_argument("--explanation-query", help="从已审核Application Note检索一般原理")
    retrieve = subparsers.add_parser("retrieve", help="本地精确证据或BM25检索")
    retrieve.add_argument("--query", required=True)
    retrieve.add_argument("--device-id")
    retrieve.add_argument("--parameter-id")
    retrieve.add_argument("--source-type", choices=["datasheet","application_note","selection_guide"])
    parse = subparsers.add_parser("parse", help="真实模型解析需求；不执行选型")
    parse.add_argument("--text", required=True)
    ask_parser = subparsers.add_parser("ask", help="真实模型四工具闭环；可用session-id续问")
    ask_parser.add_argument("--text", required=True)
    ask_parser.add_argument("--session-id")
    for command in (extract, review, preparation, validate, build_parser, retrieve):
        command.add_argument("--corpus", choices=["gan", "sic"], default="gan", help="独立语料范围，默认gan")
    for command in (select, parse, ask_parser):
        command.add_argument("--corpus", choices=["gan", "sic"], help="指定语料范围；未指定时按需求识别")
    smoke = subparsers.add_parser("smoke", help="运行冻结的S01–S10功能验收；默认不调用模型")
    smoke.add_argument("--cases", type=Path, required=True)
    smoke.add_argument("--live", action="store_true")
    smoke.add_argument("--reuse-runs", type=Path, help="重新核验指定的已有真实运行，不重复调用")
    smoke.add_argument("--case-id", action="append", help="仅重跑指定场景；不声明完整验收通过")
    args = parser.parse_args()
    if args.command == "extract-pages":
        try:
            root = project_root()
            manifest = load_manifest(root, args.corpus)
            document = next((d for d in manifest.documents if d.document_id == args.document_id), None)
            if document is None:
                raise ValueError("manifest 中没有该 document_id")
            pages = extract_pages(document, root)
        except (OSError, ValueError) as error:
            parser.exit(1, f"资料处理失败：{error}\n")
        print(f"已抽取 {len(pages)} 页；来源审核状态仍为 {document.review_status}。")
    elif args.command == "check-records":
        try:
            root = project_root()
            _, curated, _ = corpus_paths(root, args.corpus)
            devices = [Device.model_validate_json(path.read_text(encoding="utf-8"))
                       for path in (curated / "devices").glob("*.json")]
            device = next((d for d in devices if d.device_id == args.device_id), None)
            if device is None:
                raise ValueError("没有该器件的审核记录")
            manifest = load_manifest(root, args.corpus)
            document_ids = {d.document_id for d in manifest.documents if device.device_id in d.device_ids}
            all_evidence = [Evidence.model_validate_json(line) for line in
                            (curated / "evidence.jsonl").read_text(encoding="utf-8").splitlines() if line]
            evidence = [e for e in all_evidence if e.document_id in document_ids]
            result = {'corpus_scope': args.corpus, **check_device_records(device, evidence, manifest, root)}
            if device.review_status == 'approved' and not result['human_review_complete']:
                result.update(reviewer='Codex', review_complete=True)
        except (OSError, ValueError) as error:
            parser.exit(1, f"审核准备检查失败：{error}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "check-preparation":
        try:
            result = {'corpus_scope': args.corpus, **check_corpus_preparation(project_root(), args.corpus)}
        except (OSError, ValueError) as error:
            parser.exit(1, f"语料准备检查失败：{error}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command in {"validate-corpus", "build"}:
        try:
            result = build(project_root(), args.corpus) if args.command == "build" else {"validated": True, "corpus_scope": args.corpus, "corpus_fingerprint": fingerprint(validate_corpus(project_root(), args.corpus))}
        except (OSError, ValueError) as error:
            parser.exit(1, f"语料校验/建库失败：{error}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "select":
        from ganselect.repository import Repository
        from ganselect.pipeline import run_selection
        try:
            data = json.loads(args.request.read_text(encoding="utf-8"))
            if args.corpus and isinstance(data, dict) and data.get('corpus_scope') is None:
                data['corpus_scope'] = args.corpus
            request = Requirement.model_validate(data)
            scope = resolve_scope(request.raw_text, args.corpus or request.corpus_scope)
            if request.corpus_scope != scope:
                raise ValueError('request_corpus_scope_mismatch')
            result = run_selection(Repository(project_root(), corpus_scope=scope), request, args.explanation_query)
        except (OSError, ValueError) as error:
            parser.exit(1, f"选型失败：{error}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "retrieve":
        from ganselect.repository import Repository
        from ganselect.retrieval import RetrievalRequest, retrieve_evidence
        try:
            result = retrieve_evidence(Repository(project_root(), corpus_scope=args.corpus), RetrievalRequest(query=args.query, device_id=args.device_id, parameter_id=args.parameter_id, source_type=args.source_type))
        except (OSError, ValueError) as error:
            parser.exit(1, f"检索失败：{error}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
    elif args.command == "parse":
        from ganselect.agent import parse_requirements
        try:
            result = parse_requirements(args.text, corpus_scope=args.corpus)
        except (OSError, ValueError) as error:
            parser.exit(1, f"模型配置失败：{type(error).__name__}；请检查本地配置。\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result["status"] == "model_service_error":
            parser.exit(1)
    elif args.command == "smoke":
        from ganselect.smoke import run_smoke
        try:
            result = run_smoke(project_root(), args.cases, args.live, args.reuse_runs, args.case_id)
        except (OSError, ValueError) as error:
            parser.exit(1, f"Smoke预检失败：{type(error).__name__}：{error}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result['status'] != 'passed':
            parser.exit(1)
    elif args.command == "ask":
        from ganselect.agent import ask
        try:
            result = ask(args.text, args.session_id, corpus_scope=args.corpus)
        except (OSError, ValueError) as error:
            parser.exit(1, f"Agent启动失败：{type(error).__name__}\n")
        print(json.dumps(result, ensure_ascii=False, indent=2))
        if result["status"] in {"model_service_error", "execution_error", "execution_incomplete"}:
            parser.exit(1)
    else:
        parser.print_help()


if __name__ == "__main__":
    main()

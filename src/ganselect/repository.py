"""批准 JSON 是真值；SQLite 为可重建、可验证的只读派生物。"""

import hashlib
import json
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path

from ganselect.data_review import check_corpus_preparation
from ganselect.corpus_scope import corpus_paths, validate_scope
from ganselect.schemas import CorpusManifest, Device, Evidence, GeneralClaim
from ganselect.units import PARAMETER_UNITS, convert

SCHEMA_VERSION = "5"
RULE_VERSION = "e24_1"
BUILD_CONFIG = {"storage": "sqlite_json", "schema_version": SCHEMA_VERSION, "rule_version": RULE_VERSION,
                "implementation_sha256": hashlib.sha256(b"".join((Path(__file__).parent / name).read_bytes() for name in
                    ["schemas.py", "units.py", "repository.py", "rules.py", "compare.py", "pipeline.py", "verifier.py", "report.py", "retrieval.py", "corpus_scope.py"])).hexdigest()}


def canonical(value) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def digest(value) -> str:
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def load_corpus(root: Path, corpus_scope: str = 'gan') -> dict:
    manifest_path, curated, _ = corpus_paths(root, corpus_scope)
    manifest = CorpusManifest.model_validate_json(manifest_path.read_text(encoding="utf-8"))
    devices = [Device.model_validate_json(p.read_text(encoding="utf-8"))
               for p in sorted((curated / "devices").glob("*.json"))]
    evidence = [Evidence.model_validate_json(s) for s in
                (curated / "evidence.jsonl").read_text(encoding="utf-8").splitlines() if s]
    claims = [GeneralClaim.model_validate(c) for c in
              json.loads((curated / "general_claims.json").read_text(encoding="utf-8"))]
    return {"documents": sorted([d.model_dump(mode="json") for d in manifest.documents], key=lambda d: d["document_id"]),
            "devices": sorted([d.model_dump(mode="json") for d in devices], key=lambda d: d["device_id"]),
            "evidence": sorted([e.model_dump(mode="json") for e in evidence], key=lambda e: e["evidence_id"]),
            "general_claims": sorted([c.model_dump(mode="json") for c in claims], key=lambda c: c["claim_id"])}


def fingerprint(corpus: dict) -> str:
    return digest({"config": BUILD_CONFIG, "corpus": corpus})


def validate_corpus(root: Path, corpus_scope: str = 'gan') -> dict:
    prepared = check_corpus_preparation(root, corpus_scope)
    if not prepared["all_records_approved"]:
        raise ValueError("unapproved_corpus：存在未批准数据")
    corpus = load_corpus(root, corpus_scope)
    ids = []
    for device in corpus["devices"]:
        for p in device["parameters"]:
            ids.append(p["parameter_id"])
            if p["review_status"] != "approved" or p["synthetic"]:
                raise ValueError("unapproved_parameter")
            if p["name"] not in PARAMETER_UNITS:
                raise ValueError("unsupported_parameter")
            convert(p["value"] if p["value"] is not None else 1, p["unit"], PARAMETER_UNITS[p["name"]])
    if len(ids) != len(set(ids)):
        raise ValueError("duplicate_parameter_id")
    return corpus


def database_path(root: Path, corpus_scope: str = 'gan') -> Path:
    return corpus_paths(root, corpus_scope)[2]


def build(root: Path, corpus_scope: str = 'gan') -> dict:
    corpus_scope = validate_scope(corpus_scope)
    corpus = validate_corpus(root, corpus_scope)
    from ganselect.retrieval import make_chunks, retrieval_config
    config = retrieval_config(root)
    chunks = make_chunks(root, corpus, config)
    target = database_path(root, corpus_scope)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=target.parent, suffix=".sqlite", delete=False) as temp:
        temp_path = Path(temp.name)
    try:
        with closing(sqlite3.connect(temp_path)) as connection:
            connection.execute("PRAGMA foreign_keys=ON")
            connection.executescript("""
                CREATE TABLE metadata (key TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE documents (document_id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE devices (device_id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE evidence (evidence_id TEXT PRIMARY KEY, document_id TEXT NOT NULL REFERENCES documents, data TEXT NOT NULL);
                CREATE TABLE parameters (parameter_id TEXT PRIMARY KEY, device_id TEXT NOT NULL REFERENCES devices, evidence_id TEXT NOT NULL REFERENCES evidence, data TEXT NOT NULL);
                CREATE TABLE general_claims (claim_id TEXT PRIMARY KEY, data TEXT NOT NULL);
                CREATE TABLE chunks (chunk_id TEXT PRIMARY KEY, data TEXT NOT NULL);
            """)
            for d in corpus["documents"]:
                connection.execute("INSERT INTO documents VALUES (?,?)", (d["document_id"], canonical(d)))
            for d in corpus["devices"]:
                connection.execute("INSERT INTO devices VALUES (?,?)", (d["device_id"], canonical({k: v for k, v in d.items() if k != "parameters"})))
            for e in corpus["evidence"]:
                connection.execute("INSERT INTO evidence VALUES (?,?,?)", (e["evidence_id"], e["document_id"], canonical(e)))
            for d in corpus["devices"]:
                for p in d["parameters"]:
                    connection.execute("INSERT INTO parameters VALUES (?,?,?,?)", (p["parameter_id"], p["device_id"], p["evidence_id"], canonical(p)))
            for c in corpus["general_claims"]:
                connection.execute("INSERT INTO general_claims VALUES (?,?)", (c["claim_id"], canonical(c)))
            for chunk in chunks:
                connection.execute("INSERT INTO chunks VALUES (?,?)", (chunk["chunk_id"], canonical(chunk)))
            for key, value in [("retrieval_config", canonical(config)), ("chunks_digest", digest(chunks))]:
                connection.execute("INSERT INTO metadata VALUES (?,?)", (key, value))
            connection.execute("INSERT INTO metadata VALUES (?,?)", ("fingerprint", fingerprint(corpus)))
            connection.execute("INSERT INTO metadata VALUES (?,?)", ("config", canonical(BUILD_CONFIG)))
            connection.execute("INSERT INTO metadata VALUES (?,?)", ("corpus_scope", corpus_scope))
            if connection.execute("PRAGMA foreign_key_check").fetchall():
                raise ValueError("foreign_key_failure")
            connection.commit()
        temp_path.replace(target)
    finally:
        temp_path.unlink(missing_ok=True)
    return {"corpus_scope": corpus_scope, "corpus_fingerprint": fingerprint(corpus), "devices": len(corpus["devices"]),
            "parameters": sum(len(d["parameters"]) for d in corpus["devices"]), "evidence": len(corpus["evidence"]), "chunks": len(chunks), "index_digest": digest(chunks)}


class Repository:
    def __init__(self, root: Path, corpus_scope: str = 'gan'):
        self.root = root.resolve()
        self.corpus_scope = validate_scope(corpus_scope)
        self.refresh()

    def refresh(self) -> None:
        corpus = validate_corpus(self.root, self.corpus_scope)
        expected = fingerprint(corpus)
        self.source_fingerprint = digest(corpus)
        path = database_path(self.root, self.corpus_scope)
        if not path.exists():
            raise ValueError("database_missing：请先 build")
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
            if connection.execute("SELECT value FROM metadata WHERE key='corpus_scope'").fetchone() != (self.corpus_scope,):
                raise ValueError("corpus_scope_mismatch：数据库不属于当前语料范围")
            if connection.execute("SELECT value FROM metadata WHERE key='fingerprint'").fetchone() != (expected,):
                raise ValueError("stale_database：来源或规则已变化，请重建")
            if connection.execute("SELECT value FROM metadata WHERE key='config'").fetchone() != (canonical(BUILD_CONFIG),):
                raise ValueError("stale_build_config")
            actual = {}
            for table, key in [("documents", "document_id"), ("devices", "device_id"), ("evidence", "evidence_id"), ("general_claims", "claim_id")]:
                actual[table] = [json.loads(row[0]) for row in connection.execute(f"SELECT data FROM {table} ORDER BY {key}")]
            for d in actual["devices"]:
                d["parameters"] = [json.loads(row[0]) for row in connection.execute(
                    "SELECT data FROM parameters WHERE device_id=? ORDER BY parameter_id", (d["device_id"],))]
        # 规范化参数顺序再比较，可检测直接改库而不改元数据的情况。
        for d in corpus["devices"]:
            d["parameters"].sort(key=lambda p: p["parameter_id"])
        if actual != corpus:
            raise ValueError("database_tampered：派生库与curated不一致")
        self.corpus_fingerprint = expected
        self.devices = [Device.model_validate(d) for d in actual["devices"]]
        self.evidence = {e["evidence_id"]: Evidence.model_validate(e) for e in actual["evidence"]}
        self.documents = {d["document_id"]: d for d in actual["documents"]}
        self.general_claims = {c["claim_id"]: c for c in actual["general_claims"]}

    def parameter(self, parameter_id: str):
        for device in self.devices:
            for record in device.parameters:
                if record.parameter_id == parameter_id:
                    return record
        raise ValueError("unknown_parameter_id")

    def evidence_bundle(self, evidence_ids: list[str]) -> list[dict]:
        result = {}
        def visit(evidence_id):
            if evidence_id in result:
                return
            if evidence_id not in self.evidence:
                raise ValueError("missing_evidence")
            item = self.evidence[evidence_id]
            doc = self.documents[item.document_id]
            result[evidence_id] = {**item.model_dump(mode="json"), "revision": doc["revision"],
                                   "sha256": doc["sha256"], "local_path": doc["local_path"], "title": doc["title"]}
            for related in item.related_evidence_ids:
                visit(related)
        for eid in evidence_ids:
            visit(eid)
        return [result[key] for key in sorted(result)]

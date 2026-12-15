"""资料准备及参数证据契约；需求契约在对应实验中添加。"""

from datetime import date, datetime
from pathlib import Path
import re
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, HttpUrl, field_validator, model_validator


VoltageBasis = Literal["voltage_class", "continuous_rating", "breakdown_minimum"]


def voltage_basis_from_text(text: str) -> VoltageBasis | None:
    """兼容旧需求的明确电压表述；原文条款与显式标签仍须来源校验。"""
    breakdown = bool(re.search(r"击穿|breakdown", text, re.I))
    continuous = bool(re.search(r"连续\s*(?:(?:工作|额定)\s*){0,2}(?:器件\s*)?(?:漏极?源极?\s*)?(?:耐压|电压|VDS)|连续\s*额定值", text, re.I))
    if breakdown and continuous:
        raise ValueError("ambiguous_voltage_basis：击穿下限与连续额定值不能合并")
    if breakdown:
        return "breakdown_minimum"
    if continuous:
        return "continuous_rating"
    if re.search(r"等级|电压类别|voltage\s+class|器件|GaN|SiC|MOSFET", text, re.I):
        return "voltage_class"
    return None


class Document(BaseModel):
    model_config = ConfigDict(extra="forbid")

    document_id: str = Field(pattern=r"^[A-Za-z0-9_.-]+$")
    source_type: Literal["datasheet", "application_note", "selection_guide"]
    manufacturer: Literal["Infineon", "ROHM"]
    device_ids: list[str]
    title: str
    revision: str
    revision_date: date | None
    official_url: HttpUrl
    download_url: HttpUrl
    local_path: str
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    page_count: int = Field(gt=0)
    downloaded_at: datetime
    review_status: Literal["pending", "approved", "rejected"] = "pending"
    review_notes: str

    @model_validator(mode="after")
    def datasheet_has_devices(self) -> "Document":
        if self.source_type == "datasheet" and not self.device_ids:
            raise ValueError("Datasheet 必须注明适用器件；一般应用资料允许空列表")
        return self

    @model_validator(mode="after")
    def official_source(self) -> "Document":
        hosts = {"Infineon": {"www.infineon.com", "infineon.com", "www.infineon.cn"},
                 "ROHM": {"fscdn.rohm.com"}}
        for url in (self.official_url, self.download_url):
            if url.scheme != "https" or url.host not in hosts[self.manufacturer]:
                raise ValueError("资料必须来自对应厂商的官方 HTTPS 地址")
        return self

    @field_validator("local_path")
    @classmethod
    def relative_path(cls, value: str) -> str:
        path = Path(value)
        if path.is_absolute() or ".." in path.parts or path.suffix.lower() != ".pdf":
            raise ValueError("PDF 路径必须为项目内相对路径")
        return value


class CorpusManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_version: Literal["1"] = "1"
    documents: list[Document]

    @field_validator("documents")
    @classmethod
    def unique_documents(cls, values: list[Document]) -> list[Document]:
        ids = [item.document_id for item in values]
        if len(ids) != len(set(ids)):
            raise ValueError("document_id 重复")
        return values


class Evidence(BaseModel):
    model_config = ConfigDict(extra="forbid")

    synthetic: bool = False
    evidence_id: str
    document_id: str
    pdf_page: int = Field(ge=1)
    printed_page: str | None
    section_or_table: str
    quote: str = Field(min_length=1)
    bbox: tuple[float, float, float, float] | None = None
    related_evidence_ids: list[str] = Field(default_factory=list)
    review_status: Literal["pending", "approved", "rejected"] = "pending"


class ParameterRecord(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)

    synthetic: bool = False
    parameter_id: str
    device_id: str
    name: str
    value: float | None
    unit: str
    original_value_text: str
    value_type: Literal["min", "typ", "max", "nominal"]
    rating_kind: Literal["continuous", "pulsed", "transient", "recommended", "not_applicable"]
    conditions: dict[str, float | str | None]
    evidence_id: str
    review_status: Literal["pending", "approved", "rejected"] = "pending"
    missing_reason: Literal["not_disclosed", "not_reviewed", "extraction_failed"] | None = None

    @model_validator(mode="after")
    def explain_missing_value(self) -> "ParameterRecord":
        if (self.value is None) != (self.missing_reason is not None):
            raise ValueError("缺失值必须说明原因；已知值不得标记缺失")
        # 产品类别和测试条件下的击穿下限都不是连续工作额定值。
        voltage_types = {"voltage_class": "nominal", "vds_breakdown": "min"}
        if self.name in voltage_types:
            from ganselect.units import convert
            if self.value_type != voltage_types[self.name] or self.rating_kind != "not_applicable":
                raise ValueError("voltage_parameter_semantics_mismatch")
            if convert(self.value if self.value is not None else 1, self.unit, "V") <= 0:
                raise ValueError("电压规格必须为正")
        return self


class Device(BaseModel):
    model_config = ConfigDict(extra="forbid")

    synthetic: bool = False
    device_id: str
    manufacturer: Literal["Infineon", "ROHM"]
    technology_family: str | None
    package_code: str | None
    cooling_type: Literal["top_side", "bottom_side", "dual_side"] | None
    evidence_ids: dict[str, list[str]]
    missing_fields: dict[str, Literal["not_disclosed", "not_reviewed", "extraction_failed"]]
    parameters: list[ParameterRecord]
    review_status: Literal["pending", "approved", "rejected"] = "pending"
    review_notes: str


class GeneralClaim(BaseModel):
    """经人工核验后可引用的一般原理；不保存器件参数。"""

    model_config = ConfigDict(extra="forbid")
    claim_id: str
    text: str
    scope: str
    evidence_ids: list[str] = Field(min_length=1)
    forbidden_inferences: list[str]
    review_status: Literal["pending", "approved", "rejected"] = "pending"


class Constraint(BaseModel):
    """手工需求与未来解析器共用；条件键中的单位固定为 SI/°C。"""
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    constraint_id: str = Field(min_length=1)
    field: Literal["device_vds_rating_min_v", "rated_id", "rds_on", "cooling_type", "package_code", "tj_min", "tj_max", "voltage_fraction", "actual_current_a"]
    operator: Literal[">=", "<=", "=="]
    value: float | str
    unit: str | None = None
    value_type: Literal["min", "typ", "max", "nominal"] | None = None
    voltage_basis: VoltageBasis | None = None
    conditions: dict[str, float | str | None] = Field(default_factory=dict)
    source_span: str = Field(min_length=1)

    @model_validator(mode="after")
    def validate_semantics(self) -> "Constraint":
        from ganselect.units import convert, temperature
        if self.field == "device_vds_rating_min_v":
            if self.voltage_basis is None:
                self.voltage_basis = voltage_basis_from_text(self.source_span) or "continuous_rating"
            expected_type = {"voltage_class": "nominal", "continuous_rating": "max", "breakdown_minimum": "min"}[self.voltage_basis]
            if self.value_type is not None and self.value_type != expected_type:
                raise ValueError("voltage_constraint_value_type_mismatch")
        elif self.voltage_basis is not None:
            raise ValueError("voltage_basis_requires_voltage_constraint")
        targets = {"device_vds_rating_min_v": "V", "rated_id": "A", "rds_on": "ohm", "actual_current_a": "A", "voltage_fraction": "dimensionless"}
        operators = {"device_vds_rating_min_v": ">=", "rated_id": ">=", "rds_on": "<=", "tj_min": "<=", "tj_max": ">=", "voltage_fraction": "<=", "actual_current_a": ">="}
        if self.field in {"cooling_type", "package_code"}:
            if not isinstance(self.value, str) or self.unit is not None or self.operator != "==":
                raise ValueError("分类约束要求字符串、==、无单位")
            if self.field == "cooling_type" and self.value not in {"top_side", "bottom_side", "dual_side"}:
                raise ValueError("未知散热面")
        else:
            if self.operator != operators[self.field] or self.unit is None:
                raise ValueError("该字段的操作符或单位无效")
            value = temperature(self.value, self.unit) if self.field in {"tj_min", "tj_max"} else convert(self.value, self.unit, targets[self.field])
            if self.field not in {"tj_min", "tj_max"} and value <= 0:
                raise ValueError("电气阈值必须为正")
            if self.field == "voltage_fraction" and value > 1:
                raise ValueError("电压比例必须不大于1")
        return self


class OperatingContext(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    bus_voltage_v: float | None = Field(default=None, gt=0)
    max_repetitive_voltage_v: float | None = Field(default=None, gt=0)
    actual_current_a: float | None = Field(default=None, ge=0)
    current_kind: Literal["rms", "average", "peak"] | None = None
    switching_frequency_hz: float | None = Field(default=None, gt=0)
    application: str | None = None


class Requirement(BaseModel):
    model_config = ConfigDict(extra="forbid")
    raw_text: str = Field(min_length=1)
    input_source: Literal["manual", "model"] = "manual"
    corpus_scope: Literal["gan", "sic"] | None = None
    hard_constraints: list[Constraint] = Field(default_factory=list)
    soft_preferences: list[Literal["top_side", "conduction", "high_frequency", "balanced"]] = Field(default_factory=list)
    operating_context: OperatingContext = Field(default_factory=OperatingContext)

    @model_validator(mode="after")
    def source_and_ids(self) -> "Requirement":
        from ganselect.corpus_scope import resolve_scope
        self.corpus_scope = resolve_scope(self.raw_text, self.corpus_scope)
        ids = [c.constraint_id for c in self.hard_constraints]
        if len(ids) != len(set(ids)):
            raise ValueError("constraint_id 重复")
        for c in self.hard_constraints:
            if self.input_source == "model" and c.source_span not in self.raw_text:
                raise ValueError("source_span 必须来自用户原文")
        return self


class GateResult(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_id: str
    gate_id: Literal["gate_1", "gate_2", "gate_3"]
    constraint_id: str
    source_span: str
    status: Literal["pass", "reject", "unknown", "not_applicable"]
    reason_code: str
    observed_value: float | str | None = None
    parameter_ids: list[str] = Field(default_factory=list)
    evidence_ids: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)

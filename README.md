# GaNSelect-Agent

**用中文描述功率器件需求，按数据手册逐项筛选，并回到 PDF 原页核对每个参数。**

GaNSelect-Agent 收录了 12 款 650 V GaN 器件和 2 款 SiC MOSFET。模型负责理解需求和追问，Python 负责换算单位、匹配测试条件、比较数值和核验证据。已有结构化需求时，整个筛选过程可以离线运行。

![GaNSelect-Agent 工作流。选型 Agent 把用户需求整理成约束清单，遇到歧义时追问。规则核验结合手册参数、工况和原页，输出通过、排除或信息不足。](docs/assets/workflow.png)

## 示例输入

> 400 V 母线，选连续耐压至少 650 V 的 GaN，必须顶面散热。要求在 Tj = 25 °C、IG = 26 mA、ID = 7.9 A 的条件下，RDS(on) 最大值不超过 66 mΩ。

[结构化输入](examples/selection_request.json)将母线电压、器件连续耐压、散热面和导通电阻分别记录。可以修改其中的阈值或测试条件，在本地重新运行筛选。

**为什么要写明“最大值”和工况？** 如果某行只给了典型值，就无法用它证明最大值不超过 66 mΩ。即使数字更低，测试电流或温度不同也可能让这条记录无法用于判定。报告保留这些缺口，方便你决定下一步该核对哪张表。

## 快速开始

### 1. 安装并运行轻量测试

需要 Git、[uv](https://docs.astral.sh/uv/) 和 Python 3.11。以下命令在项目根目录执行，使用源码和锁定的依赖版本。

```bash
git clone https://github.com/ef1026/GaNSelect-Agent.git
cd GaNSelect-Agent
uv sync --locked
uv run ganselect --help
uv run pytest -q tests/unit/test_gates.py tests/unit/test_compare.py tests/unit/test_units.py
```

这组测试使用合成数据，无需 PDF 或 API 密钥。若中文目录下遇到编码错误，请使用 UTF-8 终端，macOS 可先执行 `export LC_ALL=en_US.UTF-8`。

### 2. 准备手册并复现示例

GaN 资料还原需要 Poppler 的 `pdftotext` 命令。macOS 可用 `brew install poppler`，Debian / Ubuntu 可用 `sudo apt install poppler-utils`。本项目验证时使用的 Poppler 版本为 26.03.0。

```bash
uv run python -m ganselect.prepare
uv run ganselect build
uv run ganselect select --request examples/selection_request.json
```

首次准备会从[厂商清单](data/manifests/corpus.json)下载 12 份数据手册和 1 份应用笔记，校验 SHA-256，再按[证据索引](data/curated/evidence_sources.jsonl)还原固定页的文字。已有 PDF 会在本地校验并复用。建库时会检查资料、参数与证据的关联，生成 SQLite 和本地检索索引。

命令行会显示候选和输出目录。打开 `outputs/runs/<run_id>/report.md` 查看逐项结论，`result.json` 和 `verification.json` 可用于程序复核。`verified: true` 表示本次资料核验通过，候选集合仍可能为空。

```bash
# 查找某一器件的原始测试条件
uv run ganselect retrieve --query "IGT65R055D2 的 Qg 测试条件是什么？"

# 使用另一份连续耐压要求
uv run ganselect select --request examples/voltage_request.json
```

### 3. 启动本地页面

```bash
uv run streamlit run app/streamlit_app.py --server.address 127.0.0.1 --server.port 8501 --browser.gatherUsageStats false
```

| 页面 | 可以做什么 | 模型服务 |
| --- | --- | --- |
| [器件对比 · Device Compare](http://127.0.0.1:8501/device_compare) | 选 2–3 款 GaN 或 2 款 SiC，并排查看典型值、最大值、工况及 PDF 原页 | 无需 |
| [智能选型 · Smart Select](http://127.0.0.1:8501) | 提交中文需求、补充或修改条件，查看约束矩阵并导出报告 | 需配置 |

**使用 SiC** 时，先单独准备[两款 Infineon 器件](data/manifests/sic.json)。两类器件独立建库，切换资料范围会开启新会话，不做跨家族排名。

```bash
uv run python -m ganselect.prepare --corpus sic
uv run ganselect build --corpus sic
```

### 4. 配置自然语言选型（可选）

将 [.env.example](.env.example) 复制为本地 `.env`，填写所选服务的 `GANSELECT_BASE_URL`、`GANSELECT_MODEL` 和 `GANSELECT_API_KEY`。模型服务需支持 HTTPS、OpenAI 兼容的 Chat Completions 和工具调用。

> 提交前请核对服务地址。未覆盖地址和模型时，[默认配置](configs/app.yaml)使用 `https://newapi.x-era.com/v1` 和 `deepseek-flash`。请只使用对应服务的密钥。自然语言请求会向该服务发送需求和相关工具结果，可能产生费用。不要提交密钥或输入保密设计资料。

```bash
uv run ganselect ask --text "400 V 母线，选连续耐压至少 650 V 的 GaN，必须顶面散热。"
```

续问时加上 `--session-id <上次返回的 ID>`。每次修改都会重新筛选、比较和核验。运行记录保存在本地 `outputs/runs/`。

## 如何复核结论

- **从需求到约束** · [需求校验](src/ganselect/requirement_guard.py)检查原文和结构化字段。母线电压、连续额定值、脉冲与瞬态指标分别处理。
- **从约束到器件** · [筛选规则](src/ganselect/rules.py)按硬约束逐项判定。[参数比较](src/ganselect/compare.py)保留值类型与测试条件，条件不兼容时只并列展示。
- **从器件到原页** · [检索](src/ganselect/retrieval.py)只使用本地固定资料。器件参数来自对应数据手册，应用笔记用于解释一般原理。[核验器](src/ganselect/verifier.py)重新计算并检查来源。页码从 PDF 文件第 1 页开始，包含封面。

## 本地复现实验

仓库提供源码、运行配置和复现所需的输入。参考判断、模型响应、评分表和报告均在本地生成。

准备 GaN 资料并建库后，先运行测试，再根据固定的手册版本和[输入条件](experiments/e32/inputs.json)生成评分参考。这两步无需模型密钥。

```bash
uv run pytest -q
uv run python experiments/e32/annotate.py
```

脚本校验输入与 PDF 的 SHA-256，再将参考判断写入 `outputs/runs/e32_reference.json`。文件已存在时不会覆盖。实验程序核对参考文件的哈希，只将需求编号和原文传给被测系统。

以下第一条命令会多次调用已配置的模型服务并产生费用。第二条命令在本地评分。每次复现请使用新的批次目录，具体方法见[实验协议](experiments/e32/protocol.md)。

```bash
uv run python experiments/e32/run.py outputs/runs/reproduction
uv run python experiments/e32/score.py outputs/runs/reproduction outputs/runs/reproduction/scoring
```

**工程边界** · 通过仅表示已检查的手册条件满足。实际开关过冲、安全工作区、热设计、电流承载和寿命仍需独立验证。当前系统不预测整机效率或总损耗。

<details>
<summary>资料下载、证据校验或建库失败时如何处理</summary>

- 厂商链接不可用时，可按清单中的 `official_url` 获取对应版本，放在 `local_path` 指定的位置，再运行准备命令。哈希不符时请核对版本，保留原文件和登记的哈希。
- PDF 哈希正确但原文校验失败时，检查 `pdftotext -v` 和锁定的 PyMuPDF 版本。抽取工具的排版差异也会影响原文哈希。
- 资料或规则变更导致数据库过期时，重新运行对应的 `ganselect build` 命令。请勿直接编辑 SQLite。

</details>

## 许可

项目原创代码采用 [MIT 许可证](LICENSE)。厂商商标、手册及引用内容归各自权利人所有。仓库不附原始 PDF、整页手册文本、模型密钥或完整运行日志。

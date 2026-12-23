<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://raw.githubusercontent.com/GAIK-project/gaik-toolkit/main/guidance_layer/website/public/logos/SVG/gaik_logo_medium_dark.svg">
    <img src="https://raw.githubusercontent.com/GAIK-project/gaik-toolkit/main/guidance_layer/website/public/logos/SVG/gaik_logo_medium.svg" alt="GAIK – Generative AI-Enhanced Knowledge Management in Business" width="380">
  </picture>
</p>

<h1 align="center">GAIK Toolkit</h1>

<p align="center">
  <b>Open-source building blocks and guidance for putting generative AI to work in knowledge work,</b><br>
  from choosing a use case to running code.
</p>

<p align="center">
  <a href="https://gaik-demo.2.rahtiapp.fi/"><img alt="Live demo" src="https://img.shields.io/badge/Live_demo-try_it-8b2287?style=for-the-badge&logo=rocket&logoColor=white"></a>
  <a href="https://gaik-project.github.io/gaik-toolkit/"><img alt="Documentation" src="https://img.shields.io/badge/Docs-read-1a6bbf?style=for-the-badge&logo=readthedocs&logoColor=white"></a>
  <a href="https://pypi.org/project/gaik/"><img alt="PyPI" src="https://img.shields.io/pypi/v/gaik?style=for-the-badge&logo=pypi&logoColor=white&label=PyPI&color=3775a9"></a>
  <a href="https://discord.gg/sgEFy96vW3"><img alt="Discord" src="https://img.shields.io/badge/Discord-join-5865F2?style=for-the-badge&logo=discord&logoColor=white"></a>
</p>

<p align="center">
  <img alt="Python 3.11+" src="https://img.shields.io/badge/python-3.11%2B-3776ab?logo=python&logoColor=white">
  <a href="https://github.com/GAIK-project/gaik-toolkit/blob/main/LICENSE"><img alt="MIT License" src="https://img.shields.io/badge/license-MIT-green"></a>
</p>

<p align="center">
  <a href="#-what-is-gaik">What is GAIK</a> ·
  <a href="#-who-is-it-for">Who is it for</a> ·
  <a href="#-ways-to-use-gaik">Ways to use it</a> ·
  <a href="#-installation">Installation</a> ·
  <a href="#-quick-start">Quick start</a> ·
  <a href="#-whats-inside">What's inside</a> ·
  <a href="#-getting-help">Getting help</a>
</p>

## 💡 What is GAIK?

GAIK stands for *Generative AI-Enhanced Knowledge Management in Business*. It is a research and development project led
by Haaga-Helia University of Applied Sciences and co-funded by the European Union. The project works with companies and
publishes the results in this toolkit, free for anyone to use.

**The problem.** Many organisations try generative AI, but few get from an experiment to a solution that creates value.
Smaller companies in particular often lack the time, money and specialists for it
([background and sources](https://gaik-project.github.io/gaik-toolkit/#why-the-toolkit-is-needed)).

**What the toolkit gives you.** Ready-made parts and proven ways of working, so that you do not have to start from zero:

- **Software** – the `gaik` Python package, with components for single tasks and modules for whole workflows
- **No-code assets** – prompts and agent skills that work without programming
- **Guidance** – how to choose a use case, plan the solution and evaluate its value and quality
- **A configuration wizard** – describe your need in plain language and get a plan and a working first version

### What you can do with it

The toolkit covers three kinds of knowledge work:

| Knowledge process | Description | Illustration |
|-----------|-------------|--------------|
| **Knowledge capture** | Extract needed information from business documents, videos, voice recordings, emails, and meeting recordings | ![Knowledge capture](https://raw.githubusercontent.com/GAIK-project/gaik-toolkit/main/images/Knowledge_capture_image.jpg) |
| **Knowledge access** | Intelligent access to organizational knowledge (document repositories, databases, wikis, CRMs) | ![Knowledge access](https://raw.githubusercontent.com/GAIK-project/gaik-toolkit/main/images/Knowledge_access_image.jpg) |
| **Knowledge synthesis** | Automatic generation of business reports, sales proposals, marketing materials, project proposals | ![Knowledge synthesis](https://raw.githubusercontent.com/GAIK-project/gaik-toolkit/main/images/Knowledge_synthesis_image.jpg) |

Examples: [incident reports from speech](https://gaik-project.github.io/gaik-toolkit/use-cases/incident-reporting/),
[purchase order processing](https://gaik-project.github.io/gaik-toolkit/use-cases/purchase-order-processing/),
[construction site diaries](https://gaik-project.github.io/gaik-toolkit/use-cases/construction-site-diary-creation/),
[semantic video search](https://gaik-project.github.io/gaik-toolkit/use-cases/semantic-video-search/) and
[report writing](https://gaik-project.github.io/gaik-toolkit/use-cases/report-writing/). See [all use cases](https://gaik-project.github.io/gaik-toolkit/use-cases/).

## 👥 Who is it for?

| You are | GAIK helps you | Start here |
| --- | --- | --- |
| **A decision-maker** | Choose where generative AI is worth using, and estimate its value | [Strategy layer](https://gaik-project.github.io/gaik-toolkit/strategy-layer/) |
| **A business analyst or process owner** | Describe a use case, plan the workflow and try it without code | [Business layer](https://gaik-project.github.io/gaik-toolkit/business-layer/), [no-code assets](https://gaik-project.github.io/gaik-toolkit/toolkit/no-code-assets/) |
| **A developer** | Build a solution from tested Python components | [Installation](#-installation), [examples](https://github.com/GAIK-project/gaik-toolkit/tree/main/implementation_layer/examples) |
| **Just curious** | See what the toolkit does, in the browser | [Live demo](https://gaik-demo.2.rahtiapp.fi/) |

GAIK is made with small and medium-sized companies in mind, but any organisation, school or individual can use it.

## 🧩 Ways to use GAIK

| Way | What you need | |
| --- | --- | --- |
| **Try the live demo** | A browser and a free account | [Open the demo](https://gaik-demo.2.rahtiapp.fi/) |
| **Use prompts and agent skills** | An AI assistant such as Claude, ChatGPT or Copilot | [No-code assets](https://gaik-project.github.io/gaik-toolkit/toolkit/no-code-assets/), [agent plugin](https://gaik-project.github.io/gaik-toolkit/toolkit/agent-plugin/) |
| **Let the wizard design a solution** | A description of your need | [Solution Configuration Wizard](#-solution-configuration-wizard) |
| **Build with the Python package** | Python 3.11 or newer, and access to a language model | [Installation](#-installation) |
| **Give the tools to your AI agent** | An agent that supports MCP, such as Claude Code, Codex or VS Code | [MCP server](#-mcp-server-and-coding-agents) |
| **Use the desktop app** (experimental) | Your own computer | [Desktop app](https://gaik-project.github.io/gaik-toolkit/desktop-app/) |

## 📦 Installation

You need Python 3.11 or newer. We recommend a [virtual environment](https://docs.python.org/3/library/venv.html).

### The whole toolkit

```bash
pip install "gaik[all]"
```

This installs all software components and modules. It is a large download, because it includes PyTorch and other
machine learning libraries. If you need only one feature, install just that part.

### A single component or module

Each component and module has its own name, called an *extra*. Put it in the brackets:

```bash
pip install "gaik[extract]"                    # one component: structured data extraction
pip install "gaik[audio-to-structured-data]"   # one module: from a recording to structured data
pip install "gaik[transcriber,classifier]"     # several at once
```

The names are listed under [What's inside](#-whats-inside).

### From source

To change the code or run the examples:

```bash
git clone https://github.com/GAIK-project/gaik-toolkit.git
cd gaik-toolkit
pip install -e ".[all]"
```

The prompts, agent skills, templates and guides are in this repository, not in the Python package.

## 🚀 Quick start

This example turns free text into structured data. Install the component first:

```bash
pip install "gaik[extract]"
```

Then give GAIK access to a language model by setting environment variables. For Azure OpenAI, the default:

```bash
AZURE_API_KEY=...
AZURE_ENDPOINT=https://<your-resource>.openai.azure.com/
AZURE_DEPLOYMENT=<your-deployment>
```

For OpenAI, set `OPENAI_API_KEY` and use `get_llm_config("openai")`. Other services are listed under
[Model providers](#-model-providers).

```python
from gaik.software_components.extractor import DataExtractor, SchemaGenerator
from gaik.software_components.llm import get_llm_config

config = get_llm_config("azure")
request = "Extract the project title, the budget in euros and the status (active or completed)."

# 1. Turn the request into a schema
generator = SchemaGenerator(config=config)
schema = generator.generate_schema(user_requirements=request)

# 2. Fill the schema from your documents
results = DataExtractor(config=config).extract(
    extraction_model=schema,
    requirements=generator.item_requirements,
    user_requirements=request,
    documents=["The Harbour Lights project is under way. We have set aside 250,000 euros for it."],
)
print(results)
# [{'project_title': 'Harbour Lights', 'budget': Decimal('250000'), 'status': 'active'}]
```

The model chooses the field names, so yours can differ a little. More examples for every component and module are in
[`implementation_layer/examples`](https://github.com/GAIK-project/gaik-toolkit/tree/main/implementation_layer/examples).

## 🧰 What's inside

### Software components

A component does one task.

| | Component | Extra |
| --- | --- | --- |
| 📄 | **Document parsing**: PDF, Word, scans, spreadsheets | `parser`, `parser-cpu` (small, no OCR), `spreadsheet-parser` |
| 🧾 | **Structured extraction** into a schema, with the quote each value rests on | `extract`, `source-tracing` |
| 🎙️ | **Transcription** and transcript enhancement | `transcriber`, `enhance-transcript` |
| 🏷️ | **Document classification** | `classifier`, `jev-classifier` |
| 🔎 | **Search**: embeddings, vector stores, reranking, answers | `embedder`, `vector-store`, `pg-vector-store`, `retriever`, `answer-generator` |
| 🗄️ | **Questions over databases and tables**: PostgreSQL, CSV and Excel | `postgres-agent`, `tabular-agent` |
| 🌐 | **Web research** with checked quotes | `web-scraper`, `web-research` |
| 🔊 | **Text-to-speech** | `text-to-speech` |
| ✅ | **Evaluation**: LLM judges and evaluators | `llm-judge`, `evaluators` |

[All software components →](https://gaik-project.github.io/gaik-toolkit/toolkit/software-components/)

### Software modules

A module combines components into a whole workflow.

| Module | What it does | Extra |
| --- | --- | --- |
| **Audio to structured data** | From a recording to filled-in fields | `audio-to-structured-data` |
| **Documents to structured data** | From documents to filled-in fields | `documents-to-structured-data` |
| **RAG workflow** | Answers questions from your documents | `rag-workflow` |
| **Report writer** | Writes a report from mixed sources, with every statement cited | `report-writer` |

[All software modules →](https://gaik-project.github.io/gaik-toolkit/toolkit/software-modules/)

### 🧭 Solution Configuration Wizard

The wizard is an AI assistant that helps you go from a business problem to a working first version of a solution. You
describe the problem in your own words, for example: *"Our supervisors report safety incidents by phone, and someone
types them into a form afterwards."* You do not need to know which AI tools or models could solve it.

**How it works**

1. **It asks about your need.** What goes in, what should come out, who checks the result and what rules apply. If
   something important is missing, it asks instead of guessing.
2. **It designs the solution.** It chooses suitable parts of the toolkit and draws the workflow as a diagram, showing what
   the AI does and what people do.
3. **It builds a first version.** You get a small working program to try with your own files.
4. **It improves it with you.** You say what should change, and the wizard updates the design and the program.
5. **It writes the documents.** A business summary, a technical description, guides for users and developers, and a plan
   for evaluating the quality.

You review and approve the main steps before the wizard moves on.

**Why use it**

- **Start without AI expertise.** The wizard makes the technical choices with you, based on what you need.
- **Test an idea early.** You can try a working version before you invest in full development.
- **Agree on the solution together.** Business people can review the diagram, and developers get the code and the
  technical description of the same solution.
- **Build on tested parts.** Solutions use the toolkit's components instead of starting from zero.

It suits tasks such as extracting data from documents or recordings, answering questions from your own documents, and
writing reports. The result is a first version to test and develop further, not a finished product.

**How to start**

- **In the browser:** open [Wizard V2](https://wizard-v2-web-gaik.2.rahtiapp.fi). You need an approved account, which you
  can request on the [Solution Wizard page](https://gaik-demo.2.rahtiapp.fi/solution-wizard) of the demo.
- **In Claude Code or Claude Desktop:** open this repository and type `/solution-wizard`.

Read more in the [wizard guide](https://gaik-project.github.io/gaik-toolkit/guidance-layer/solution-configuration-wizard/). Developers find the
technical details and other ways to run it in the
[wizard README](https://github.com/GAIK-project/gaik-toolkit/blob/main/implementation_layer/solution_wizard/README.md).

### 🔗 MCP server and coding agents

The MCP server gives an AI agent six tools: parse a document, transcribe a recording, generate fields, extract fields
with evidence, classify a text and write the fields to Word.

```bash
uvx --from "gaik[mcp]" gaik-mcp --root . --env-file .env
```

`--root` limits file access to one folder, and `--env-file` keeps the keys out of the client's settings. See
[Operations and MCP server](https://gaik-project.github.io/gaik-toolkit/toolkit/operations-and-mcp/).

Your coding agent can also set up everything for you: the package, the MCP server and the agent skills. Give Claude Code,
Codex, Cursor or VS Code this line:

```text
Set up GAIK for me. Fetch https://gaik-project.github.io/gaik-toolkit/agent-setup.md and follow it.
```

Every documentation page is also available as markdown for agents: [llms.txt](https://gaik-project.github.io/gaik-toolkit/llms.txt).

## 🔌 Model providers

The same code runs with any supported provider. Only the name in `get_llm_config(...)` changes.

| Provider | `get_llm_config(...)` | Install |
| --- | --- | --- |
| Azure OpenAI (default) | `"azure"` | `pip install gaik` |
| OpenAI | `"openai"` | `pip install gaik` |
| CSC Aitta, other OpenAI-compatible servers | `"aitta"`, `"openai_compatible"` | `pip install gaik` |
| Google Gemini, Vertex AI | `"google"`, `"vertex"` | `pip install "gaik[llm-google]"` |
| Anthropic, Anthropic on Microsoft Foundry | `"anthropic"`, `"anthropic_foundry"` | `pip install "gaik[llm-anthropic]"` |
| Any LiteLLM model (optional backend) | `"litellm"`, e.g. `model="azure/..."` | `pip install "gaik[llm-litellm]"` |

- Structured output and embeddings depend on the model you pick. Audio components run on OpenAI and Azure only.
- The default OpenAI/Azure model is `gpt-6-luna` (0.7.x used `gpt-5.4`). To keep another model, set
  `AZURE_DEPLOYMENT` or `OPENAI_MODEL`, or pass `model=...`.
- Older code keeps working: `get_openai_config(use_azure=...)` and `create_openai_client(config)` are unchanged.

More in the [multi-provider guide](https://gaik-project.github.io/gaik-toolkit/toolkit/multi-provider-llm/) and the
[configuration reference](https://github.com/GAIK-project/gaik-toolkit/blob/main/implementation_layer/README.md#configuration--environment-variables).

## 🏗️ How the toolkit is organised

The toolkit has seven layers, from strategy to security. Each has its own folder in this repository:

| Layer | What it helps with | Contents |
| --- | --- | --- |
| [Strategy](https://github.com/GAIK-project/gaik-toolkit/tree/main/strategy_layer) | Choosing use cases and preparing the organisation | Use case selection framework, AI maturity assessment, GenAI success canvas |
| [Requirements](https://github.com/GAIK-project/gaik-toolkit/tree/main/requirements_layer) | Describing what the solution must do | Requirement templates, test cases |
| [Business](https://github.com/GAIK-project/gaik-toolkit/tree/main/business_layer) | Designing the use case and its workflow | GenAI product canvas, workflow templates, work system definitions |
| [Implementation](https://github.com/GAIK-project/gaik-toolkit/tree/main/implementation_layer) | Building the solution, with or without code | `gaik` package, no-code assets, wizard, demo app, examples |
| [Evaluation](https://github.com/GAIK-project/gaik-toolkit/tree/main/evaluation_layer) | Measuring business value and output quality | Value evaluation framework, [evaluation methods with results](https://gaik-project.github.io/gaik-toolkit/evaluation-layer/) |
| [Security and compliance](https://github.com/GAIK-project/gaik-toolkit/tree/main/security_compliance_layer) | Keeping the solution safe and lawful | Security guidelines, compliance checks |
| [Guidance](https://github.com/GAIK-project/gaik-toolkit/tree/main/guidance_layer) | Taking a solution from idea to use | Implementation process, documentation site |

![The layers of the GAIK toolkit](https://raw.githubusercontent.com/GAIK-project/gaik-toolkit/main/images/Toolkit_layers.jpg)

## 📚 Documentation

- [Documentation site](https://gaik-project.github.io/gaik-toolkit/) – guides for every layer, component and module
- [How to start with the toolkit](https://gaik-project.github.io/gaik-toolkit/guidance-layer/#how-to-start-with-the-toolkit) – a path for each role
- [Use cases](https://gaik-project.github.io/gaik-toolkit/use-cases/) – complete examples from business need to solution
- [Evaluation results](https://gaik-project.github.io/gaik-toolkit/evaluation-layer/) – how well the components work, and how we measured it

## 💬 Getting help

- **Questions and discussion:** [Discord](https://discord.gg/sgEFy96vW3)
- **Bugs and ideas:** [GitHub issues](https://github.com/GAIK-project/gaik-toolkit/issues)
- **Support for companies:** [what we offer](https://gaik-project.github.io/gaik-toolkit/guidance-layer/#gaik-support-for-companies), or write to [info@gaik.ai](mailto:info@gaik.ai)
- **Security problems:** report them privately, as the [security policy](https://github.com/GAIK-project/gaik-toolkit/blob/main/SECURITY.md) explains

## 🤝 Contributing

Contributions are welcome. Read the [contribution guide](https://github.com/GAIK-project/gaik-toolkit/blob/main/guidance_layer/CONTRIBUTING.md), and open an
[issue](https://github.com/GAIK-project/gaik-toolkit/issues) before you start a larger change.

## 📜 License

This project is licensed under the MIT License – see [`LICENSE`](https://github.com/GAIK-project/gaik-toolkit/blob/main/LICENSE) for details.

<p>
  <img src="https://raw.githubusercontent.com/GAIK-project/gaik-toolkit/main/guidance_layer/website/public/logos/eu_logo.png" alt="Co-funded by the European Union" width="240">
</p>

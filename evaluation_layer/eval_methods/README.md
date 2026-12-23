# Evaluation Methods

This directory contains evaluation methods, metrics, and assessment tools for GAIK solutions.

## Purpose

The evaluation methods layer provides:

- **Performance Metrics**: Quantitative measures for assessing GenAI solution quality, accuracy, and efficiency
- **Evaluation Scripts**: Automated evaluation workflows for generic use cases
- **LLM-as-Judge**: Evaluation approaches where language models assess output quality
- **Test Cases & Ground Truth**: Reference data and input-output pairs for validation
- **Benchmarking**: Tools for comparing different approaches or configurations

## Structure

Evaluation methods are organized by:

- **Generic Use Case**: Each generic use case may have associated evaluation methods
- **Knowledge Process**: Evaluations specific to extraction, capture, or generation processes
- **Metric Type**: Accuracy, latency, cost, user satisfaction, etc.

## Available evaluation methods

| Folder | Evaluates |
|--------|-----------|
| [`parsing_eval/`](parsing_eval/README.md) | Document parsing: GAIK's parsers compared on the public ParseBench benchmark, and a real company's purchase orders |
| [`classification_eval/`](classification_eval/README.md) | Document classification (`DocumentClassifier`): 100 documents of eight types and none, in PDF, Word and scans |
| [`extraction_eval/`](extraction_eval/README.md) | Structured data extraction |
| [`transcription_eval/`](transcription_eval/README.md) | Speech transcription: WER/CER, aligned errors and raw vs enhanced transcripts; a subfolder holds the [Finnish ASR benchmark](transcription_eval/finnish_asr_benchmark/README.md) |
| [`transcription_eval/finnish_dialect_asr/`](transcription_eval/finnish_dialect_asr/README.md) | Finetuning Finnish ASR: a Whisper large-v3 for dialect speech, fine-tuned by GAIK, free on Hugging Face, with its results and how to use it |
| [`translation_eval/`](translation_eval/README.md) | Finnish-to-English translation: blind LLM-judge error points, BLEU, chrF and TER |
| [`RAG_eval/`](RAG_eval/README.md) | Retrieval-augmented generation: the passages found and the final answers, on questions with known answers |
| [`data_agents_eval/`](data_agents_eval/README.md) | Questions over tables and databases (`TabularAgent`, `PostgresAgent`): short facts, longer answers and questions without an answer |
| [`report_writing_eval/`](report_writing_eval/README.md) | Report writing: six criteria scored against the sources, with planted-mistake and repeatability tests |
| [`video_search_eval/`](video_search_eval/README.md) | Video moment search |
| [`Solution wizard evaluation/`](Solution%20wizard%20evaluation/README.md) | Solution Configuration Wizard: nine use cases across models |

Evaluations kept next to what they test:

| File | Contents |
|------|----------|
| [AI Act screening](../../implementation_layer/solution_wizard/ai_act_screening/EVALUATION.md) | Five test cases of the wizard's preliminary EU AI Act screening, with their outcome |
| [Purchase order processing skill](../../implementation_layer/no-code-assets/agent-skills/skills/purchase-order-processing/EVALUATION.md) | Test scenarios with expected behaviour, no results |
| [Report writing skill](../../implementation_layer/no-code-assets/agent-skills/skills/report-writing/EVALUATION.md) | Test prompts with pass criteria, no results |

## Usage

Evaluation methods are used to:

1. **Validate Solutions**: Ensure generic use cases produce expected results
2. **Compare Approaches**: Benchmark different software components or configurations
3. **Monitor Performance**: Track solution quality over time in production
4. **Continuous Improvement**: Identify areas for enhancement through systematic assessment

---

*This directory is part of the Evaluation Layer in GAIK's layer-based architecture.*

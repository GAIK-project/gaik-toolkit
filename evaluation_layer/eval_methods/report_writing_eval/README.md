# Report Writing Evaluation

Checks a finished report against the material it was written from and scores it on six
criteria, each from 0 to 10. Scripts do the checking and the scoring; a judge model
answers only small fixed questions. Tested on two reports written with GAIK's report
writer (December 2026).

The evaluation is packaged as an agent skill,
[`evaluate-reports`](../../../implementation_layer/no-code-assets/agent-skills/skills/evaluate-reports/README.md).

---

## 1. Evaluation Metrics

### 1.1 List of Metrics

| Criterion | What it measures |
|-----------|------------------|
| **Faithfulness** | Whether each statement in the report is supported by the sources |
| **Coverage** | Whether the facts of an approved checklist are in the report |
| **Template adherence** (optional) | Whether the required sections, order, length and format were followed |
| **Instructions** | Whether the instructions given to the writer were followed |
| **Citations** (optional) | Whether each factual statement has a citation that supports it |
| **Clarity** | Whether the text is clear, from ten fixed yes/no questions |

### 1.2 Scoring

Every criterion is a share of checks passed:

```text
Criterion score = 10 × checks passed / checks made
Overall score   = average of the criteria that apply
```

- The criteria are unweighted.
- A criterion that does not apply is N/A and is left out of the average. A report without a
  template can therefore still reach 10.
- The scripts compute the scores. The judge model never gives a number.

### 1.3 Pass or Needs Correction

A high average can hide one serious error, so the result is shown beside the score. A report
**needs correction**, whatever its score, when it:

- contradicts a fact marked critical in the checklist, or
- lacks a required section.

### 1.4 Metric Descriptions

#### Faithfulness

- Definition:
  - Share of factual statements whose facts are all in the sources or follow directly from them.
- Components:
  - *Supported*, *contradicted* (a source says otherwise) or *not in the sources*. The last two fail.
- Business interpretation:
  - A low score means that the report contains errors or invented content.

#### Coverage

- Definition:
  - Share of checklist facts that the report states, in any wording and any section.
- Components:
  - The checklist is drafted from the sources before the report is read, and a person approves it.
    It also holds what the report must admit, such as missing documents and conflicting sources.
- Business interpretation:
  - A low score means that the reader is not told something important.

#### Template adherence

- Definition:
  - Share of approved template rules met. Checked by code only.
- Components:
  - Required sections and their order, word limits, tables with given columns, lists, fixed text.
- Business interpretation:
  - Used only when the format is binding. A sample report given for style is not a template.

#### Instructions

- Definition:
  - Share of the writer's instructions followed, each turned into one yes/no check.

#### Citations

- Definition:
  - Share of factual statements that have a citation whose source supports the statement.
- Business interpretation:
  - A true statement with a wrong citation passes Faithfulness and fails here.

#### Clarity

- Definition:
  - Share of ten fixed questions answered yes, for example "Can every sentence be understood on one
    reading?" The full list is in the skill's
    [criteria](../../../implementation_layer/no-code-assets/agent-skills/skills/evaluate-reports/references/criteria.md).
- Business interpretation:
  - The most subjective criterion. Read its findings, not only its score.

---

## 2. Evaluation Tools / Code

### 2.1 Python Scripts

The scripts are in the skill's
[`scripts/`](../../../implementation_layer/no-code-assets/agent-skills/skills/evaluate-reports/scripts)
folder and run in this order:

- **`prepare.py`**: turns the report and the sources into text and splits the report into numbered statements.
- **`check_rules.py`**: checks the checklist's quotes, the required sections and the template rules. No model.
- **`judge.py`**: asks the judge model the fixed questions, checks every quote and saves the verdicts.
- **`score.py`**: computes the scores and writes `evaluation.json` and `evaluation.md`. No model.

### 2.2 How Results Are Kept Consistent

- Code does everything that needs no judgement.
- The checklist is approved once and reused; the questions and their wording are fixed.
- Each question is asked three times, and the majority counts.
- A supporting or contradicting verdict needs a word-for-word quote that code finds in the text.
- Verdicts are saved, so evaluating the same report again gives the same result.
- The judge is a named model from another provider than the report's writer.

### 2.3 Evaluation Data

| File | Content |
|------|---------|
| `data/<case>/report.md` | The evaluated report |
| `data/<case>/checklist.json` | Facts with source quotes, and instruction checks |
| `data/project_meeting/template.json` | Template rules of the meeting report |
| `data/<case>/sources/` | The sources as text, so that the evaluation can be repeated exactly |
| `data/<case>/evaluation.md` | Scores and every finding (for the meeting report, with the template) |
| `data/<case>/planted_mistakes*` | The planted mistakes, the changed report and its evaluation |

All source material is synthetic. It belongs to the example cases
[house condition assessment](../../../implementation_layer/examples/software_modules/report_writer/house_condition_assessment)
and [project meeting](../../../implementation_layer/examples/software_modules/report_writer/project_meeting).

---

## 3. Evaluations / Comparisons

### 3.1 Evaluation Setup / Context

- Reports: written with GAIK's ReportWriter on Azure OpenAI.
- Models: `gpt-6.1-terra` as normalizer and writer, `gpt-6.1-sol` as reviewer, `gpt-6-luna` as curator
  and `gpt-4o-transcribe` for the recordings.
- House condition assessment: three site recordings and five documents; 78 statements, 30 checklist facts.
- Project meeting: one recording and four documents; 30 statements, 21 checklist facts.
- Judge: `claude-sonnet-5-6`, three votes per question.
- Checklists: drafted from the sources before the reports were read. They have **not yet been
  approved by a person**, so treat the scores as a test of the method, not as a benchmark.

### 3.2 Scores

| Criterion | House condition assessment | Project meeting | Project meeting, sample as template |
|-----------|---------------------------:|----------------:|------------------------------------:|
| Faithfulness | 10.0 | 9.7 | 9.7 |
| Coverage | 9.7 | 7.1 | 7.1 |
| Template adherence | N/A | N/A | 10.0 |
| Instructions | 8.8 | 10.0 | 10.0 |
| Citations | 9.8 | 9.7 | 9.7 |
| Clarity | 8.0 | 9.0 | 9.0 |
| **Overall** | **9.2** | **9.1** | **9.2** |
| Result | Pass | Pass | Pass |

In the last column, the sample report's structure was treated as binding, with word limits
set for this test.

### 3.3 Planted Mistakes

Twenty mistakes were planted in copies of the two reports. A mistake counts as found when the
check for that statement, instruction or section fails.

| Type of mistake | Planted | Found |
|-----------------|--------:|------:|
| Changed fact (year, area, reading, date, owner, decision) | 12 | 12 |
| Invented fact | 2 | 2 |
| Citation moved to a wrong source, or removed | 2 | 2 |
| Instruction no longer followed | 2 | 2 |
| Required section removed | 2 | 2 |
| **Total** | **20** | **20** |

The overall score fell from 9.2 to 7.2 (house) and from 9.1 to 6.8 (meeting), and both reports
changed from pass to needs correction.

### 3.4 Repeatability

Each report was judged five times from the start, without saved verdicts.

| Criterion | House condition assessment | Project meeting |
|-----------|---------------------------:|----------------:|
| Faithfulness | 10.0 | 9.7 |
| Coverage | 9.7 | 7.1 |
| Instructions | 8.1–8.8 | 10.0 |
| Citations | 9.8 | 9.7 |
| Clarity | 8.0–9.0 | 8.0–10.0 |
| **Overall** | **9.1–9.4** | **8.9–9.3** |

With saved verdicts, evaluating the same report again gave the same result without a model call.

### 3.5 Second Judge

The same reports and checklists, judged by `gemini-4-hydrogen` with three votes.

| Criterion | House: Claude | House: Gemini | Meeting: Claude | Meeting: Gemini |
|-----------|--------------:|--------------:|----------------:|----------------:|
| Faithfulness | 10.0 | 10.0 | 9.7 | 9.7 |
| Coverage | 9.7 | 9.7 | 7.1 | 6.2 |
| Instructions | 8.8 | 9.4 | 10.0 | 8.6 |
| Citations | 9.8 | 9.8 | 9.7 | 9.3 |
| Clarity | 8.0 | 8.0 | 9.0 | 10.0 |
| **Overall** | **9.2** | **9.4** | **9.1** | **8.8** |

### 3.6 Key Findings / Observations

- **Omissions were the main weakness of the meeting report.** It leaves out the January 15 beta
  date, the 85% progress of the mobile app and the five critical bugs already fixed.
- **The house report is accurate but not complete.** All its statements are supported, but it does not
  mention a failed window seal, state the overall condition or list the documents it relied on.
- **Faithfulness, Coverage and Citations did not change between runs.** Clarity caused most of the
  variation.
- **The two judges came close.** Their overall scores differ by 0.2 and 0.3 points, and they marked the
  same statement as contradicted. Single criteria differ by up to 1.4, so compare reports with one judge.
- **Differences under about 0.4 points in the overall score should not be read as real.**

---

## 4. Performance Issues (Errors)

### 4.1 List of Common Error Categories

| Error Type | Description | Example from the tests |
|-----------|-------------|------------------------|
| **Omitted fact** | An important fact in the sources is not in the report | The beta release date is missing from the meeting report |
| **Overstated fact** | The report leaves out an exception that its source gives | "No deployments" during the freeze, although the policy allows emergency ones |
| **Citation too narrow** | The cited source supports only part of the statement | A 1998 report cited for the system's age in 2026 |
| **Instruction missed** | Something the writer was told to include is not there | No overall condition in the house report's summary |
| **Unexplained or varying terms** | A lay reader cannot follow a term, or one thing has two names | "Residual current device"; "ventilation unit" and "supply air unit" |

### 4.2 Limitations of the Judge

- The judge can be strict: a sentence that combines a cited fact with a conclusion may fail Citations.
- Where two sources differ, the judge can fail a statement that follows one of them. The meeting notes
  say "no deployments", so the overstated fact above is open to discussion.
- One wrong detail repeated in three sentences counts as three failed statements.
- The planted mistakes were clear ones. Subtle changes of meaning have not been tested.
- Two synthetic cases in English are too few to rank report writers or models.

---

## 5. Improvement Strategies

### 5.1 High-Level Improvement Strategies

- Tell the writer which facts must appear, as required items for each section.
- Read contradicted facts and missing critical facts first; they matter more than the average.
- Have a subject expert approve each checklist, and reuse it for every version of the report.

### 5.2 Mapping Table: Performance Issues → Improvement Strategies

| Performance issue / error | Improvement strategy |
|--------------------------|----------------------|
| Omitted fact | Add the fact type to the section's required items |
| Overstated fact | Ask the writer to keep exceptions and limits that the source gives |
| Citation too narrow | Cite every source used, and keep conclusions in their own sentence |
| Instruction missed | Turn the instruction into a required item of the section |
| Unexplained or varying terms | Name the audience in the instructions, and give the terms to use |

---

## Reproduction Notes (Usage Guide)

Run from the repository root. `S` is the skill's `scripts` folder.

```bash
S=implementation_layer/no-code-assets/agent-skills/skills/evaluate-reports/scripts
D=evaluation_layer/eval_methods/report_writing_eval/data/house_condition_assessment

python $S/prepare.py --report $D/report.md --source $D/sources --work work
python $S/check_rules.py --work work --checklist $D/checklist.json
python $S/judge.py --work work --checklist $D/checklist.json \
    --provider anthropic --model claude-sonnet-5-6 --allow-unapproved
python $S/score.py --work work --out result
```

- `--allow-unapproved` is needed because no person has approved these checklists. The result says so.
- With the original files as `--source`, the recordings are transcribed again and may be worded
  differently. `check_rules.py` then names each checklist quote that needs correcting.
- For a report with a template, add `--template template.json` to `check_rules.py`.

---

## Integration with GAIK Toolkit

### Evaluating a Report from the Report Writer

The [`generate-structured-reports`](../../../implementation_layer/no-code-assets/agent-skills/skills/generate-structured-reports/README.md)
skill saves its sources as text. Give that folder as the source, and nothing is converted twice:

```bash
python $S/prepare.py --report workspace/report/report.md \
    --source workspace/normalized --work work
```

The judge runs on GAIK's LLM layer, so any provider that the layer supports can be the judge.

### Supported Use Cases

- **Checking one report** before it is used, whether AI or a person wrote it
- **Comparing report writers, prompts or models** on the same sources with the same checklist
- **Construction, inspection, incident and meeting reports**, with or without a template

---

## Installation & Setup

### 1. Install Dependencies

```bash
pip install "gaik[report-writer]"
pip install "gaik[llm-anthropic]"   # only for a Claude judge
```

### 2. Configure API Access

Set the judge provider's key as an environment variable, for example `ANTHROPIC_API_KEY`, or
`AZURE_API_KEY` and `AZURE_ENDPOINT`. The report and its sources are sent to that provider.

---

## Related Resources

- **Skill**: [evaluate-reports](../../../implementation_layer/no-code-assets/agent-skills/skills/evaluate-reports/README.md)
- **Use case: Report Writing**: [gaik-project.github.io/gaik-toolkit/use-cases/report-writing](https://gaik-project.github.io/gaik-toolkit/use-cases/report-writing/)
- **LLM-as-Judge Validation**: [gaik-project.github.io/gaik-toolkit/evaluation-layer/llm-judge](https://gaik-project.github.io/gaik-toolkit/evaluation-layer/llm-judge/)
- **Evaluation Methods Overview**: [../README.md](../README.md)
- **Project Website**: [gaik.ai](https://gaik.ai)

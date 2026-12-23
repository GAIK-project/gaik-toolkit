# Evaluating reports

An agent skill that checks a finished report against the material it was written from and scores it
on six criteria, each from 0 to 10. It works on reports written by AI or by people.

| Criterion | What it tells you |
|---|---|
| Faithfulness | Whether the statements are supported by the sources |
| Coverage | Whether the important facts are in the report |
| Template adherence (optional) | Whether the required structure, length and format were followed |
| Instructions | Whether the writer's instructions were followed |
| Citations (optional) | Whether the citations support their statements |
| Clarity | Whether the text is clear, from ten fixed yes/no questions |

The overall score is the plain average of the criteria that apply. Beside it the report gets **pass**
or **needs correction**; a contradicted critical fact or a missing required section always means the
latter.

## What you need

- Python 3.11 or later with `pip install "gaik[report-writer]"`
- An API key for a judge model, from another provider than the one that wrote the report
- The report, its sources, the instructions it was written from and, if there was one, the template

The text of the report and the sources is sent to the judge's provider.

## How it works

1. You give the agent the report and its sources.
2. The agent drafts a checklist of facts from the sources, and you approve it.
3. Scripts check the structure, ask the judge model small fixed questions (three votes each), check
   every quote against the text and compute the scores.
4. The agent explains the result. It cannot change a score.

The result is `evaluation.md` for reading and `evaluation.json` for further use.

Example request:

> Use the evaluate-reports skill to check report.docx against the files in sources/. There is no
> template.

Results on two example reports:
[Report Writing Evaluation](https://github.com/GAIK-project/gaik-toolkit/tree/main/evaluation_layer/eval_methods/report_writing_eval).

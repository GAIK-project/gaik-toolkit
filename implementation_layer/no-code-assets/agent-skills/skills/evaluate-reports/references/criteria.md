# Criteria and scoring

Each criterion is a share of checks passed: `score = 10 x passed / checked`, shown with one
decimal. The scripts count; the judge model never gives a number.

| Criterion | One check is | Passes when |
|---|---|---|
| Faithfulness | one statement with a fact in it | every fact in it is in the sources or follows directly from them |
| Coverage | one fact of the approved checklist | the report states it, in any wording and any section |
| Template adherence | one approved template rule | the report meets it |
| Instructions | one check of the approved checklist | the report follows all of it |
| Citations | one factual statement | it has a citation, and the cited sources support it |
| Clarity | one of ten fixed questions | the answer is yes |

**Overall** is the unweighted average of the criteria that apply. Template adherence is N/A
without a template, Citations with `--no-citations`, and Instructions without checks.

**Result** is `needs correction` when at least one of these is true, and `pass` otherwise:

- the report contradicts a fact marked critical in the checklist
- a required section is missing (from the checklist's `required_sections` or the template)

A missing critical fact lowers Coverage and is listed with "yes" in the Critical column. It does not
change the result by itself.

## Details

**Statements.** Code splits the report: one sentence or one table row is one statement. A statement
without any fact to check is left out of the count.

**Faithfulness.** `contradicted` means that a source says otherwise; `not in the sources` means that
no source covers it. Both fail. A recommendation passes when the finding behind it is in the
sources. When sources disagree, a statement that gives one side and names its source passes.

**Citations.** A citation is text in square brackets, or text in parentheses that contains a source
file's name. A sentence without one uses the next citation in the same paragraph. A statement that
the sources lack something needs none. Sections listed in `citations_not_needed_in` are not checked.

**Clarity questions**

1. Can every sentence be understood on one reading?
2. Is every abbreviation and specialist term either common for the report's audience or explained?
3. Is it always clear what words such as "it", "this" and "they" refer to?
4. Is the same thing called by the same name throughout the report?
5. Is the report free of sections that contradict each other?
6. Is the report free of the same point repeated within one section?
7. Does every section contain only content that belongs under its heading?
8. Does every recommended or agreed action say concretely what is to be done?
9. Can the reader tell confirmed facts from uncertain, missing or conflicting ones?
10. Is the text free of spelling errors, grammar errors and leftover drafting text?

## What keeps the result stable

- Code does everything that needs no judgement: splitting, template rules, quote checks, scores.
- The questions, their wording and their order are fixed, and the checklist is approved and saved.
- Every question is asked three times and the majority counts. Without a majority the cautious
  verdict is used: not found, missing or not followed.
- A quote must be in the text word for word, apart from layout and punctuation. A supporting or
  contradicting quote that code cannot find is asked for once more, then counts as not found. A
  clarity problem without a quote from the report does not count.
- Verdicts are saved under a hash of the question, the material and the model. The same report gives
  the same result; a changed report is judged again only where the material sent has changed.

A new judge model or a changed prompt can move the scores. Compare only results that show the same
judge and prompt version in `evaluation.json`.

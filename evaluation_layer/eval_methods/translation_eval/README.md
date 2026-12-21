# Translation Evaluation

This evaluation measures how well AI models translate domain-specific speech. The use case is Finnish dental education videos, which need to be translated into English and Swedish. Finnish is a resource-constrained language, and dental terminology makes accurate translation harder still. This evaluation covers **Finnish to English** only, as no Swedish data is available. It uses standard evaluation metrics to compare state-of-the-art models from OpenAI, Anthropic and Google.

**Result:** GPT-6.2 Astra and GPT-6.2 Sol translate best and are tied with each other. Both make clearly fewer errors than the Claude and Gemini models tested. The findings come from AI judges and have not yet been checked by a person.

## 1. What was tested

**Data.** 20 clips of Finnish dental education speech from the University of Helsinki, translated from corrected Finnish transcripts. This tests translation only, not speech recognition. Both sets are published in this folder and are always reported separately.

| Set | Clips | English reference translation | Published here |
|-----|------:|-------------------------------|----------------|
| A | 10 | Annotated by people | Yes, in [`data/set_a/`](data/set_a/) |
| B | 10 newer | Drafted by the Helsinki-NLP `opus-mt-tc-big-fi-en` model, then lightly edited by Finnish dental students | Yes, in [`data/set_b/`](data/set_b/) |

**Models.** `gpt-6.2-astra`, `gpt-6.2-sol`, `claude-opus-5-5`, `claude-sonnet-5-5`, `gemini-4-argon` and `gemini-4-carbon`. Each translated every clip of both sets once, with the provider's default settings and the [same short prompt](prompts/translate.system.txt). The prompt given to the Claude and Gemini models had two extra lines about output fields, which they ignored.

## 2. Metrics

The main metric is **error points**: AI judges read the Finnish source and mark the errors in a translation. BLEU, chrF and TER compare a translation with a reference translation and are reported as background (section 4).

| Metric | Technical meaning | Business meaning | Better |
|--------|-------------------|------------------|--------|
| **Error points** | (10 × critical + 5 × major + 1 × minor errors) per 100 Finnish words | How much needs correcting, weighted by how serious it is | Lower |
| **Major errors per clip** | Errors marked major or critical, per clip of about 400 Finnish words | Mistakes that could mislead a student | Lower |
| **Terminology errors** | Errors in the terminology category, per 100 Finnish words | Wrong dental terms that a clinician would notice | Lower |
| BLEU | Overlap of 1 to 4 word sequences with the reference, with a penalty for short output | How closely the wording follows the reference | Higher |
| chrF | F-score of character sequences shared with the reference, weighting recall (β = 2) | The same, but more tolerant of word forms and spelling | Higher |
| TER | Insertions, deletions, substitutions and shifts needed to reach the reference, divided by its length | Editing effort needed to match that particular reference | Lower |

**Severity.** *Critical* misleads the reader or makes a passage unusable. *Major* changes the meaning or uses a clearly wrong term. *Minor* is a small inaccuracy or awkwardness that does not change the meaning.

**Judges.** GPT-6.2 Astra, Claude Opus 5.5 and Gemini 4 Argon. Each sees only the Finnish source and one English text, without the model's name. A judge never scores a model from its own provider, so each model has two judges. The [judge prompt](prompts/README.md) is published.

**Making judges comparable.** The GPT judge marks far more errors than the other two. Each judge's strictness is estimated from the texts that judges share, and its rates are divided by that factor (2.6 to 2.7 for GPT, about 0.6 for Claude and Gemini). This applies to all three error metrics.

## 3. Results

### 3.1 Translation quality

Error points with a 95 % interval over clips. Lower is better.

| Model | Error points, set A | Error points, set B | Major errors per clip (A / B) | Terminology errors (A / B) |
|-------|--------------------:|--------------------:|------------------------------:|---------------------------:|
| **GPT-6.2 Astra** | **0.68** (0.26–1.13) | **0.58** (0.36–0.80) | 0.2 / 0.2 | 0.06 / 0.08 |
| **GPT-6.2 Sol** | **0.65** (0.33–1.03) | **0.85** (0.46–1.31) | 0.2 / 0.3 | 0.07 / 0.23 |
| Claude Opus 5.5 | 1.96 (1.42–2.60) | 1.86 (1.18–2.68) | 0.8 / 0.9 | 0.10 / 0.34 |
| Gemini 4 Carbon | 2.02 (1.50–2.50) | 2.32 (1.73–2.92) | 0.6 / 0.8 | 0.18 / 0.32 |
| Gemini 4 Argon | 2.57 (1.86–3.37) | 2.58 (1.88–3.32) | 0.5 / 0.9 | 0.21 / 0.39 |
| Claude Sonnet 5.5 | 3.37 (2.21–4.84) | 4.59 (2.80–7.08) | 1.4 / 2.8 | 0.25 / 0.85 |
| *Reference translation* | *8.27 (7.17–9.68)* | *19.09 (15.36–23.24)* | *3.7 / 12.2* | *0.56 / 2.60* |

**What this means in practice.** For a clip of about 400 Finnish words, the GPT models' 0.6 to 0.9 points equal roughly two to four minor slips, and a major error turns up in about one clip out of four. Claude Sonnet 5.5 averages one to three major errors in every clip.

- **The GPT models lead on both sets.** Each is clearly ahead of all four other models. The lead also shows when the same judge scores both.
- **GPT-6.2 Astra and Sol are tied.** Astra has fewer points on set B, but the difference is within the uncertainty on both sets.
- **Claude Opus 5.5 and the two Gemini models are close.** Opus and Gemini Carbon cannot be told apart.
- **Claude Sonnet 5.5 has the most errors**, although on set A it is not clearly behind Gemini Argon.

### 3.2 What goes wrong

- **GPT models:** mostly occasional mistranslations.
- **Claude and Gemini models:** mostly unnatural English, followed by wrong terms, grammar errors and mistranslations.
- **Terminology example:** *skannausjatke* is a "scan body". Claude Sonnet 5.5 often wrote "scan extension".
- **Spoken Finnish:** colloquial words are sometimes translated literally, such as a tooth number as "this six" instead of "this first molar".

## 4. Closeness to the reference

Computed with [sacrebleu](https://github.com/mjpost/sacrebleu) on the unchanged texts. **This table is not a quality ranking.**

| Model | BLEU ↑ A | chrF ↑ A | TER ↓ A | BLEU ↑ B | chrF ↑ B | TER ↓ B |
|-------|---------:|---------:|--------:|---------:|---------:|--------:|
| GPT-6.2 Astra | 22.0 | 61.6 | 74.3 | 23.7 | 61.3 | 67.0 |
| GPT-6.2 Sol | 21.7 | 60.7 | 72.2 | 22.3 | 59.6 | 67.4 |
| Claude Opus 5.5 | 34.2 | 69.4 | 56.7 | 32.9 | 66.8 | 54.4 |
| Gemini 4 Carbon | 33.7 | 69.8 | 59.5 | 35.8 | 68.7 | 53.2 |
| Gemini 4 Argon | 35.7 | 71.4 | 56.9 | 39.6 | 70.5 | 48.6 |
| Claude Sonnet 5.5 | 34.8 | 70.0 | 55.7 | 35.3 | 68.0 | 52.7 |
| *Helsinki-NLP opus-mt-tc-big* | *26.7* | *64.2* | *67.4* | *68.2* | *81.8* | *26.2* |

The two models with the fewest errors come last here. These metrics reward wording that matches the reference, and the references are weak:

- **The judges find many errors in the references themselves** (8 points on set A, 19 on set B).
- **Set B's references favour the model that drafted them.** The Helsinki-NLP model scores 68 BLEU on set B and 27 on set A. It was not judged here.
- **The references often keep literal or spoken wording**, such as "spoon" for an impression tray (*lusikka*). A translation that uses the correct term is penalised.

## 5. Limits

- The judges are AI models. No person has checked their error annotations.
- Each model was run once, and each translation judged once by each judge.
- The strictness adjustment is an estimate. Treat small differences as ties.
- The domain is narrow, so the ranking may not carry over to other subjects.
- Swedish has not been evaluated.

**Next steps:** have a Finnish-speaking dental expert check a sample of the annotations, correct the reference translations against an agreed glossary, and add Swedish data.

## 6. How to run it

```bash
cd evaluation_layer/eval_methods/translation_eval
pip install -r requirements.txt
python src/score.py
```

`score.py` reproduces the set A and set B figures above from the saved judgements, without any API calls (except the Helsinki-NLP row, whose translations are not included). It prints one table per set. TER takes a few minutes on long texts.

To translate and judge again, set the variables listed in [`src/llm_clients.py`](src/llm_clients.py), then:

```bash
python src/translate.py GPT-6.2-Sol-run2=gpt-6.2-sol
python src/mqm_judge.py --output results/new_judgements.jsonl
python src/score.py --judgements results/new_judgements.jsonl
```

`translate.py` translates every set in `data/` and keeps existing files, so use a new folder name or remove the old one to translate again. `mqm_judge.py` judges every set too.

**Your own data.** Add a folder `data/set_c/` (or any `set_<name>`) with the Finnish texts in `source_fi/`, reference translations in `ground_truth/` and one folder per model in `translation_results/`, with the same file names throughout. Each set is scored on its own. Start a folder name with `GPT`, `Claude` or `Gemini` so that a judge skips its own provider; other folders are scored by all three judges.

| Path | Content |
|------|---------|
| `src/translate.py` | Translates the Finnish texts |
| `src/mqm_judge.py` | Runs the blind judges |
| `src/score.py` | Calculates all metrics |
| `prompts/` | Translation and judge prompts |
| `data/set_a/`, `data/set_b/` | Finnish sources, references and the six models' translations, one folder per set |
| `results/judgements.jsonl` | Every error the judges marked, on both sets (the `set` field says which) |

## Appendix: scores by judge

Error points before the strictness adjustment (set A / set B). A dash means the judge and model share a provider.

| Model | GPT judge | Claude judge | Gemini judge |
|-------|----------:|-------------:|-------------:|
| GPT-6.2 Astra | – | 0.45 / 0.44 | 0.38 / 0.27 |
| GPT-6.2 Sol | – | 0.43 / 0.51 | 0.38 / 0.53 |
| Claude Opus 5.5 | 4.92 / 5.68 | – | 1.34 / 0.98 |
| Claude Sonnet 5.5 | 7.78 / 10.17 | – | 2.47 / 3.29 |
| Gemini 4 Argon | 7.02 / 8.36 | 1.40 / 1.26 | – |
| Gemini 4 Carbon | 6.80 / 7.77 | 0.81 / 1.08 | – |
| *Reference translation* | *16.19 / 33.30* | *5.24 / 14.24* | *6.35 / 13.12* |

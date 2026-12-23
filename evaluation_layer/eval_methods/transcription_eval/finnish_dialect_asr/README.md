# Finetuning Finnish ASR

ASR (automatic speech recognition) turns speech into text. Ready-made ASR models handle standard Finnish well and dialects badly. The GAIK
project trained Whisper large-v3 on open Finnish dialect interviews; it halves the errors on
dialect speech. It is the best open model we tested on dialects. One paid API, Gemini 4 Hydrogen (November 2026), is slightly ahead. Everything (code, results, figures) is in
**[GAIK-project/finnish-asr](https://github.com/GAIK-project/finnish-asr)**.

🤗 [Model](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects) ·
🗂️ [Training data](https://huggingface.co/datasets/GAIK-project/skn-finnish-dialects-asr) ·
🔊 [Listen and compare](https://gaik-project.github.io/finnish-asr/listen.html) ·
📖 Story: [suomeksi](https://gaik-project.github.io/finnish-asr/story/story.fi.html) ·
[in English](https://gaik-project.github.io/finnish-asr/story/story.en.html)

![Dialect test word error rate of every model: Gemini 4 Hydrogen asked for standard Finnish 19.0 %, our main model 19.4 %, our first model 21.1 %, every other model 34 % or more, base Whisper 40.4 %](images/dialect-ranking.svg)

## Why a model of our own

- **Whisper large-v3, the open model we started from, gets 40.4 % of the words wrong in dialect speech**, against 7.4 % in
  standard Finnish read aloud.
- **The other models we tested in October 2026 were not good enough either**: the best of them, Gemini 3.5 Flash, got
  34.7 % wrong, and OpenAI's gpt-4o-transcribe 62.5 %.
- A transcript with that many mistakes cannot be used for search, summaries or data extraction.

## Results

| Model | Dialects (SKN) WER % | Dialects (LA-murre): meaning points | Read (FLEURS) WER % | Parliament (VoxPopuli) WER % |
|---|--:|--:|--:|--:|
| **Ours, main model** (since 21 Oct 2026) | 19.4 | **11.7** ² | 7.6 | 11.1 |
| Ours, first model (`v1.0`) | 21.1 | 14.2 | 7.6 | 10.8 |
| Whisper large-v3 | 40.4 | 25.0 | 7.4 | 12.7 |
| Gemini 4 Hydrogen ⁴ | **19.0** ¹ | 11.6 ⁴ | **2.2** ¹ | 9.7 ¹ |
| Gemini 3.5 Flash | 34.7 ¹ | 27.2 ¹ | 5.1 | 11.5 |
| OpenAI gpt-transcribe ⁴ | 41.4 | – | 4.7 | 10.2 |
| OpenAI gpt-4o-transcribe | 62.5 | 34.2 | 4.0 | 11.4 |
| ElevenLabs Scribe v2 | 44.9 | – | 3.3 | **9.1** |
| Google Chirp 3 | 41.3 | – | 4.8 | 11.6 |
| NVIDIA Nemotron 3.5 Transcribe ³ | 47.6 | – | 8.2 | 11.1 |

Lower is better. WER: wrong, missing and extra words per 100 reference words. Meaning points:
meaning-error points per 100 reference words from a blind LLM judge (Claude Opus 5.5, 583 segments;
critical error 10 points, major 5, minor 1; dialect forms, fillers and punctuation are not errors).
How they are counted: [finnish_asr_benchmark](../finnish_asr_benchmark/README.md#meaning-points).
¹ asked for standard Finnish. ² judge round 5 (the first model 14.0 in the same round; the other rows are round 4).
³ released 28 Oct 2026 and measured two days later with its card's vLLM server and benchmark
prompts. Its card makes no claim about dialects, and lists FLEURS and VoxPopuli among its training sources.
⁴ measured on 14 Dec 2026. Gemini 4 Hydrogen's lead over our model on SKN is within chance (95 % interval −1.1 to +0.4
points). On LA-murre it was judged in round 7, where our main model got 13.4: 1.8 points ahead (95 % interval 0.3 to 3.3),
and a second judge agrees. Compare within a round only. Whether Google trained on these corpora is unknown. Three more
models from that day are in [finnish_asr_benchmark](../finnish_asr_benchmark/README.md#results).

![Word error rate of Whisper large-v3, our model, gpt-transcribe and Gemini 4 Hydrogen on SKN dialects, FLEURS and VoxPopuli](images/across-sets.svg)

A second dialect corpus (LA-murre, 10 localities no model was trained on) has dialect-spelled
references, so blind LLM judges (Claude Opus 5.5, GPT-6.1-sol, gpt-oss-120b) counted meaning errors
instead of WER. All three put our main model first, our models far ahead, and gpt-4o-transcribe and
Gemini 3.5 Flash behind plain Whisper:

![Three blind LLM judges on LA-murre: our main model first with every judge; gpt-4o-transcribe, Gemini 3.5 Flash and base Whisper far behind](images/judges.svg)

The main model since 21 Oct 2026 adds 72 h of Finnish parliament speech (Aalto corpus, via Kielipankki) and
56 h of LA-murre interviews to the first model's data. It is level with or better than every earlier version on every
test, and writes names, acronyms and terms more often right: on held-out parliament speech with tagged names and
terms 12.4 % WER against the first model's 13.7 %. Earlier versions are branches and tags of the same model:

- [`v1.0`](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects/tree/v1.0): the first published model
  (13 Oct 2026), with the long-form, timestamp and judge measurements.
- [`la-murre`](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects/tree/la-murre): `v1.0` + 56 h of
  LA-murre interviews; SKN 19.7 % WER, 11.6 meaning points on LA-murre.
- [`all-skn`](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects/tree/all-skn): trained on all 50 SKN
  municipalities, 13.1 meaning points on LA-murre.

## How it was made

![How we made it: dialect speech, Opus adds punctuation, training on LUMI, word-error test, blind LLM judge, published on Hugging Face](images/pipeline.svg)

- **Data:** 62 h of dialect interviews from 38 municipalities (SKN, Kotus, CC BY 4.0), each
  sentence with a person's standard-Finnish transcript, plus FLEURS and VoxPopuli. The 10 test
  municipalities were kept out of training.
- **Training:** LoRA on Whisper large-v3, 6.5 h on one AMD MI250X on LUMI (the first model about 3 h).
- **Use it for** dialect and older speakers' speech, above all when the audio must stay on your own hardware. For standard Finnish full of brand names, plain
  Whisper large-v3 or an API service is better ([finnish_asr_benchmark](../finnish_asr_benchmark/README.md)).

Details, every model's numbers, the timestamp variant and the limits:
[finnish-asr README](https://github.com/GAIK-project/finnish-asr#readme).

## Use the model

The model is free on Hugging Face (Apache 2.0):
**[GAIK-project/whisper-large-v3-fi-dialects](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects)**.
It runs on your own computer or server; a GPU is recommended, because without one it is slow.

```bash
pip install "transformers>=5" torch soundfile
```

```python
import soundfile as sf
from transformers import pipeline

asr = pipeline("automatic-speech-recognition", model="GAIK-project/whisper-large-v3-fi-dialects")
audio, rate = sf.read("clip.wav", dtype="float32")  # mono, up to 30 s
result = asr({"raw": audio, "sampling_rate": rate}, generate_kwargs={"language": "fi", "task": "transcribe"})
print(result["text"])
```

- **Longer recordings:** cut them into pieces of 15 to 25 s at quiet moments, or the model can start to repeat itself.
  [Ready-made code](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects/blob/v1.0/README.md#use-it) is on the
  card of `v1.0`.
- **Sentence times:** add `revision="timestamps"`, with the settings on
  [its card](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects/blob/timestamps/README.md).
- **Names and terms you know in advance:** add `revision="glossary"` and give them as a list, as
  [its card](https://huggingface.co/GAIK-project/whisper-large-v3-fi-dialects/blob/glossary/README.md) shows.

## Attribution and acknowledgement

Suomen kielen näytteitä, Kotus, via Kielipankki, CC BY 4.0,
[urn:nbn:fi:lb-2020112937](http://urn.fi/urn:nbn:fi:lb-2020112937). Lauseopin arkiston
murrekorpus, University of Turku and Kotus, via Kielipankki, CC BY-ND 4.0,
[urn:nbn:fi:lb-2020112935](http://urn.fi/urn:nbn:fi:lb-2020112935), used for testing and to train
the main model and the `la-murre` branch (its rewritten texts are not published). Aalto Finnish Parliament ASR Corpus
2008–2020 v2, Aalto University, via Kielipankki, CLARIN PUB +BY +PRIV +ND,
[urn:nbn:fi:lb-2022052002](http://urn.fi/urn:nbn:fi:lb-2022052002), used to train the main model. FLEURS (Google, CC BY 4.0), VoxPopuli (Meta, CC0). Base model
[openai/whisper-large-v3](https://huggingface.co/openai/whisper-large-v3), Apache 2.0.
Developed by Akseli Leskinen ([laguagu](https://github.com/laguagu)), Haaga-Helia University of
Applied Sciences, GAIK project.

We acknowledge CSC – IT Center for Science, Finland for awarding this project access to the LUMI
supercomputer, owned by the EuroHPC Joint Undertaking, hosted by CSC (Finland) and the LUMI
consortium through CSC – IT Center for Science, Finland. The Nemotron row was measured on CSC's Roihu supercomputer; we
acknowledge CSC – IT Center for Science, Finland, for computational resources.

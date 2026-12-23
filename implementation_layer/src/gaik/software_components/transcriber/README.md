# Transcriber

Transcribe audio and video files with configurable transcription backends and optional transcript error fixing.

## Installation

```bash
pip install gaik[transcriber]
pip install "gaik[transcriber,llm-google]"  # with Gemini as the transcription model
```

## System Requirements

- For basic API transcription of supported formats, no extra system dependency is required.
- For chunking and video decoding through PyDub, install `ffmpeg`. Gemini also needs it for
  any file other than a WAV, MP3 or FLAC of at most 14 MB.

```bash
ffmpeg -version
```

## Quick Start

```python
from gaik.software_components.transcriber import Transcriber, get_openai_config

config = get_openai_config(use_azure=True)

transcriber = Transcriber(
    api_config=config,
    output_dir="transcripts",
    enhanced_transcript=True,
    allow_partial=False,  # True: a chunk that fails is marked instead (Chunking Behavior)
)

result = transcriber.transcribe(file_path="meeting.mp3")
print(result.raw_transcript)
print(result.enhanced_transcript)
print(result.usage)  # token counts, or audio_seconds for whisper-1; empty for local Whisper
```

## Transcription Models

`transcription_model` supports only:
- `"whisper"`
- `"whisper-1"`
- `"gpt-4o-transcribe"`
- `"gpt-transcribe"`
- `"gemini-4-hydrogen"`
- `"whisper_local"`

Resolution policy:
- If `transcription_model` is not provided:
  - Azure uses the config value, typically `whisper` or `gpt-4o-transcribe`
  - OpenAI uses the config value, falling back to `whisper-1`
- If `transcription_model="whisper"` or `"whisper-1"`:
  - Azure resolves to the configured Azure transcription deployment, typically `whisper`
  - OpenAI resolves to `whisper-1` — plain `whisper` is not a valid OpenAI model id and returns a 404
- If `transcription_model="gpt-4o-transcribe"` or `"gpt-transcribe"`:
  - Azure/OpenAI both use that name; on Azure it is the deployment's name
- If `transcription_model="gemini-4-hydrogen"`:
  - needs a `vertex` or `google` config (see [Gemini](#gemini)), which runs no other model
- If `transcription_model="whisper_local"`:
  - ignores `use_azure`
  - uses the local transcription endpoint through `whisper_local.py`

- With a LiteLLM config (`get_llm_config("litellm", ...)`, extra `llm-litellm`; gaik newer than 0.18.0):
  - the config must name its `transcription_model` (`LITELLM_TRANSCRIPTION_MODEL`), such as
    `azure/<deployment>`; without one it is refused with `NotImplementedError`
  - that model is used, whatever `transcription_model` says, except `"whisper_local"`

With any other config an explicit `transcription_model` wins over the one in `api_config`.

## Gemini

```python
from gaik.software_components.llm import get_llm_config
from gaik.software_components.transcriber import Transcriber

transcriber = Transcriber(
    api_config=get_llm_config("vertex"),  # or "google" for the Gemini API
    transcription_model="gemini-4-hydrogen",
    language="fi",
    default_prompt="Write the words exactly as spoken, keeping the dialect forms.",
)
result = transcriber.transcribe("interview.mp3", custom_context="Names: Kometankuja.")
```

Gemini is a general model, so it gets an instruction with the recording:

- The built-in instruction asks for the transcript only: nothing translated, summarised, left
  out or added, and no timestamps or speaker labels. With `language="fi"`, and with `"auto"`
  when the speech is Finnish, it asks for standard Finnish word forms, also when the speaker
  uses a dialect. Any other language is written as it is spoken.
- `default_prompt` and `custom_context` are added after it, and the model is told to follow them
  where the two differ. So they can carry instructions ("write the words exactly as spoken") as
  well as names and terms. The built-in instruction always stays.

Vertex AI requests stay in the EU unless the config names another location.

- An answer without text means that Gemini heard no speech, and gives an empty transcript. The
  reverse does not always hold: Gemini is told to output nothing when nobody speaks, and gave
  nothing for noise and for 20 seconds of digital silence, but five seconds of digital silence
  still came back as a sentence nobody had said.
- An answer that Gemini did not finish (a transcript longer than one answer holds, for example)
  raises an error instead of returning part of the transcript.
- Even a short recording can take a minute or more.

## Chunking Behavior

- Every remote model (all but `whisper_local`) goes through the same
  guard: the file is sent in a single request when it is within both `max_size_mb` and
  `max_duration_seconds`, and split with PyDub otherwise.
- OpenAI refuses any request longer than **1400 s** (`audio duration ... is longer than
  1400 seconds which is the maximum for this model`), so `max_duration_seconds` defaults
  to `1200` and is capped at 1400 even if you pass a larger value. Lower it freely; raising
  it above the ceiling has no effect.
- `whisper_local` uses the local transcription server path and does not use PyDub chunking.
- When a chunk cannot be transcribed, `transcribe` raises a `RuntimeError` that names the
  chunk's time range, and the remaining chunks are not sent. Pass `allow_partial=True` to
  get the transcript with a `[Transcription failed for segment N]` line under that chunk's
  timestamp instead; `result.failed_segments` then lists each failed chunk
  (`{"segment": 2, "start_seconds": 40.0, "end_seconds": 80.0}`), and is empty when none
  failed. A run in which every chunk failed (a wrong key, a missing deployment) raises a
  `RuntimeError` even with `allow_partial=True`: markers alone are no transcript.

## Input limits

`max_size_mb` and `max_duration_seconds` decide only when a file is split. The total
length is limited by `limits=InputLimits(...)`: `max_media_seconds` (6 hours), and
`max_media_bytes` (off by default). The length is read with ffprobe (60 s timeout) or, when
ffprobe cannot read it, from the decoded audio, and a file over a limit raises
`InputLimitError` before the first transcription call. Video-to-audio extraction for
`whisper_local` stops after 30 minutes.

## Transcript Error Fixing

If `enhanced_transcript=True`, the transcriber runs the raw transcript through the standalone `enhance_transcript` software component.

- Input: raw transcript text
- Output: corrected transcript text
- Returned in:
  - `result.enhanced_transcript`

Optional pass-through instructions:
- `enhanced_transcript_instructions`

If `enhanced_transcript_instructions` is provided, it is forwarded to the second pass of `TranscriptEnhancer` as `additional_instructions`.

`enhancement_max_change_ratio` (default `0.25`) is passed to `TranscriptEnhancer` as `max_change_ratio`. A pass that changes digits or more than that share of the letters is refused and the text before it is kept; the refusals are in `TranscriptionResult.enhancement_refused_passes` (see the enhance_transcript README).

Example:

```python
transcriber = Transcriber(
    api_config=config,
    enhanced_transcript=True,
    enhanced_transcript_instructions="Keep company names and product names exactly as written.",
)
```

Note: the result field name remains `enhanced_transcript` for compatibility, even though it now contains the corrected transcript returned by `TranscriptEnhancer`.

## Local Whisper Mode

When using `transcription_model="whisper_local"`, pass:
- `local_api_base` (required)
- `local_api_key` (required)

The audio and the key go only to the address set in `LOCAL_TRANSCRIBER_API_BASE` (plain
http works for that address), to this machine, or to a host in `GAIK_ALLOWED_ENDPOINT_HOSTS`
or `api_config["allowed_endpoint_hosts"]`. Any other `local_api_base` raises
`EndpointNotAllowedError` when the transcriber is built, so read it from that variable.

Optional local parameters:
- `language="auto"`
- `diarization=False`
- `speaker_count=None`
- `min_speakers=None`
- `max_speakers=None`
- `initial_prompt=None`

If these local-only options are given while the model is not `whisper_local`, they are ignored with a message. `language` is the exception: it works with every model.

### How `language` works with cloud models

With an OpenAI or Azure model, a two-letter ISO-639-1 code such as `language="fi"` is sent as the API's `language` field, in the single request and in every chunk of a long recording. `language="auto"` sends no `language`, so the provider detects it. Any other value (`"finnish"`, `"FI"`, `"fi-FI"`) raises `ValueError` before a request is made.

### How `language` works with `whisper_local`

When `transcription_model="whisper_local"`, the `language` value is sent to the remote Whisper server and used there to select the ASR model.

Typical behavior with the current HH server implementation:
- `language="fi"`:
  - uses `Finnish-NLP/whisper-large-finnish-v3-ct2`
- `language="en"`:
  - uses `large-v3` with English
- `language="auto"`:
  - uses `large-v3` with automatic language detection

So the combination works in two layers:
- `transcription_model="whisper_local"` selects the local/remote Whisper server path
- `language` selects the ASR model or language mode inside that server

## Basic API

```python
from gaik.software_components.transcriber import Transcriber

transcriber = Transcriber(
    api_config=config,
    output_dir="workspace",
    compress_audio=True,  # backward-compatible, currently not used
    enhanced_transcript=True,
    max_size_mb=25,
    max_duration_seconds=1200,
    default_prompt=None,
    transcription_model=None,
    enhanced_transcript_instructions=None,
    language="auto",
    diarization=False,
    speaker_count=None,
    min_speakers=None,
    max_speakers=None,
    initial_prompt=None,
    local_api_base=None,
    local_api_key=None,
)

result = transcriber.transcribe(
    file_path="audio.mp3",
    custom_context="",
    use_case_name=None,
    compress_audio=None,  # backward-compatible, currently not used
)
```

Transcription requests to OpenAI's models omit the prompt parameter by default. Set default_prompt or
pass custom_context when you need to provide context in the language spoken in the audio,
such as names and terms: the model reads the prompt as text that precedes the audio, not
as instructions ([Gemini](#gemini) does read them as instructions). A long recording is sent in
chunks, and every chunk request carries that context; after a successful chunk, the next
request adds the end of its transcript after the context, except on Gemini, where each chunk
gets the same instruction. initial_prompt applies only to local Whisper transcription.

## Environment Variables

| Variable | Required | Description |
|----------|----------|-------------|
| `AZURE_API_KEY` | Azure mode | Azure OpenAI API key |
| `AZURE_ENDPOINT` | Azure mode | Azure OpenAI endpoint URL |
| `OPENAI_API_KEY` | OpenAI mode | OpenAI API key |
| `AZURE_API_VERSION` | Optional | API version |
| `AZURE_TRANSCRIPTION_MODEL` | Optional | Azure transcription deployment/model |
| `OPENAI_TRANSCRIPTION_MODEL` | Optional | OpenAI transcription model |
| `GOOGLE_PROJECT_ID`, `GOOGLE_APPLICATION_CREDENTIALS` | Gemini on Vertex AI | Project and credentials |
| `GOOGLE_API_KEY` | Gemini API | API key |

## Examples

- `implementation_layer/examples/software_components/transcriber/transcriber_example.py`
- `implementation_layer/examples/software_components/transcriber/transcriber_exmaple_local_model.py`

## License

MIT - see `LICENSE`.

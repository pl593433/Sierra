# GoEmotions in Sierra

Sierra's existing Gemini Live session recognizes emotions expressed in desktop
voice, typed, and paired-dashboard conversations. When emotion matters to the
reply, the model calls `conversation_emotion` with zero or more label IDs and
one confidence level. The action validates those IDs and returns guidance for
the same reply. The model can acknowledge distress and joy together, explain
something more gently when the user is confused, or answer directly when
the wording is neutral. Routine commands and confirmations can proceed without
the action.

## Data and storage

GoEmotions lives in `~/Desktop/Sierra Data/Given Data/Emotional & Social/GoEmotions`,
Sierra's existing emotional and social knowledge category alongside Psychology.
The integration uses the official filtered training split. Each of its 43,410
headerless TSV rows contains a comment, comma-separated label IDs, and a Reddit
comment ID. All 28 label IDs occur in the file, and 7,102 rows have multiple
labels. The installation includes the official label ordering and Apache
License 2.0 text. [Dataset documentation](https://github.com/google-research/google-research/tree/master/goemotions) · [License](https://github.com/google-research/google-research/blob/master/LICENSE)

| File | Bytes |
| --- | ---: |
| `train.tsv` | 3,519,053 |
| `emotions.txt` | 248 |
| `LICENSE` | 11,358 |
| `source.json` | 611 |
| **Total** | **3,531,270** |

`source.json` records the provenance, row counts, file sizes, and SHA-256
digests. There is no on-disk index. Eight reviewed, short examples are selected
by comment ID from the local TSV, including multi-label examples. The runtime
uses only those examples for few-shot guidance. The remaining locally stored
rows provide the original reference split. No packages, pretrained model,
additional dataset splits, or duplicate dataset files are required.

To reproduce the installation on another machine, place the upstream
[`train.tsv`](https://raw.githubusercontent.com/google-research/google-research/master/goemotions/data/train.tsv),
[`emotions.txt`](https://raw.githubusercontent.com/google-research/google-research/master/goemotions/data/emotions.txt),
and [`LICENSE`](https://raw.githubusercontent.com/google-research/google-research/master/LICENSE)
in the directory above and restart Sierra. When the example files are missing
or unreadable, Sierra can still use the taxonomy through its existing model.

## Labels and uncertainty

Admiration, amusement, anger, annoyance, approval, caring, confusion,
curiosity, desire, disappointment, disapproval, disgust, embarrassment,
excitement, fear, gratitude, grief, joy, love, nervousness, optimism, pride,
realization, relief, remorse, sadness, surprise, and neutral.

- Confidence is qualitative. Unclear or malformed assessments produce no
  labels. Tentative assessments prompt careful wording. The response uses
  neutral for clearly non-emotional wording and gives specific labels
  precedence when the model also emits neutral.
- English examples come from Reddit and reflect annotation and domain bias.
  Hindi and Hinglish rely on Gemini's multilingual understanding. Sarcasm,
  indirect speech, and transcription errors can reduce reliability. This is
  prompt-based classification, with no fine-tuning or accuracy benchmark.
- The classifier is for conversational tone. Its output cannot authorize
  actions or establish a diagnosis. Sierra omits these tool arguments and
  results from local logs, action history, and long-term memory. As part of
  normal Live operation, Gemini sees the current conversation, example
  snippets, and classification tool exchange. Existing transcript storage
  still applies to spoken or typed conversation.

## Offline recognition and EmpatheticDialogues

Sierra's offline agent handles personal disclosures and can acknowledge a
disclosure before reporting the result of a supported music or volume request
in the same turn. It asks a gentle follow-up for unclear disclosures when
there is no command. When available, its local Vosk speech recognizer
supplies the transcript. `core/offline_emotion.py` fits a lightweight multi-label
classifier in memory from the installed GoEmotions TSV when it first needs
learned English features. Explicit vocabulary cues cover some English, Hindi,
and Hinglish wording. Unclear or negated wording can produce no labels.
The classifier analyzes words in the transcript. Pitch and vocal delivery
are outside its scope.

The attached EmpatheticDialogues ZIP contained research code and its license.
Two short listener openings were reviewed and selected from the official
training data. Sierra uses them for positive or difficult English disclosures
and adds its own follow-up question. `replies.json` records the source rows
and attribution to Hannah Rashkin, Eric Michael Smith, Margaret Li, and
Y-Lan Boureau. A copy of the CC BY-NC 4.0 license is stored alongside it.
These excerpts are for noncommercial use.
[EmpatheticDialogues source](https://github.com/facebookresearch/EmpatheticDialogues)

The two new files add 19,916 bytes for a combined **3,551,186 bytes** in
`Emotional & Social`. Offline classification creates no disk index or
model file. The separate English speech model already supported by Sierra,
Vosk small English 0.15, was installed at
`~/.cache/vosk/vosk-model-small-en-us-0.15` and occupies about 71 MB
uncompressed. The Hindi model is installed in the same cache at
`vosk-model-small-hi-0.22` and occupies about 82 MB uncompressed.
Sierra compares local English and Hindi hypotheses, retaining the English
candidate when Hindi evidence is weak. This is a heuristic for one transcript
per turn. Hinglish words can be emitted in Devanagari or missed, especially
when the sentence switches languages repeatedly.
[Vosk models](https://alphacephei.com/vosk/models)

The offline tests in `tests/test_offline_emotion.py` cover mixed
emotions, learned inference, Hindi and Hinglish text, uncertainty,
normal and mixed command routing, language selection, and the reviewed
dialogue openings.

## Code and verification

- `actions/conversation_emotion.py` loads the examples, declares the tool,
  validates estimates, and returns tone guidance.
- `main.py` adds the guidance to the existing Live model configuration and
  dispatches the action without caching or recording its payload.
- `tests/test_conversation_emotion.py` verifies all 28 labels, mixed emotion,
  uncertainty, invalid input, missing assets, storage, and Live dispatcher
  behavior with a simulated Hindi grief assessment.

Run the focused suite with
`.venv/bin/python -m unittest discover -s tests -p 'test_conversation_emotion.py'`.
The full local suite passed 66 tests. Its existing Google OAuth test requires
permission to bind a local loopback socket.

With sockets disabled, local decoding and supportive response checks passed
on synthetic English, Hindi and Hinglish recordings. The built-in microphone
opened and returned audio in a speaker-to-microphone test. That capture did
not yield a usable recognition of the test phrase. Live microphone recognition
remains unverified.

Synthetic typed inputs sent through Sierra's Live configuration also returned
audio replies with these multi-label estimates:

| Scenario | Labels |
| --- | --- |
| English, excited about a new job and nervous about starting | excitement, nervousness |
| Hindi, mourning a parent | grief, sadness |
| Hinglish, relieved that a problem was solved | joy, relief |

The Hinglish case completed in a separate run after the combined smoke test
timed out. The smoke tests exercised the Live model and tool dispatcher
without a desktop microphone.

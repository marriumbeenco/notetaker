# Notetaker

Meeting notes for in-person and online meetings in English and Urdu. It recognises who is speaking, writes the transcript as spoken (English stays English, Urdu in Roman Urdu), and creates English notes where every point links to the exact words and audio it came from.

## Setup (once)

**New here? Follow [GETTING_STARTED.md](GETTING_STARTED.md).** In short:

1. Download the ZIP (green **Code** button → **Download ZIP**), extract it to a permanent folder, and double-click **setup.bat**.
2. Paste three free keys into the `.env` file that opens: **GROQ_API_KEY**, **GEMINI_API_KEY** and **HF_TOKEN**. The guide shows where to get each one.
3. Start the app with the **Notetaker** icon on the Desktop. Closing the window does not stop the app; use **Quit app** (bottom left) to stop it. Server log: `logs/server.log`.

Needs Windows 10/11, Chrome or Edge, Python 3.12 (setup offers to install it) and about 4 GB of disk space.

## Using it

1. **New meeting**: choose **In this room** or **Online**, tick who is taking part, press **Start recording**.
2. Press **End meeting**. Processing takes several minutes.
3. **Review**: name any "Speaker 1, 2…" in the Speakers tab (with "remember" ticked, the voice is recognised in later meetings), check the lines marked for checking, click any citation to hear the moment, then **Approve notes**.

Voice samples on the **Team voices** page are optional.

## Two kinds of notes

- **Quick summary**: a short overview, one line per topic, and **all** decisions, action items (who / what / deadline) and open questions. The decisions, actions and questions are copied from the detailed notes by the app, so none are left out. The overview and topic lines are written only from the checked detailed notes, and each links to the detailed points it came from.
- **Detailed notes**: topic by topic, in order: who said what, concerns, numbers and dates, decisions, action items and open questions, each with exact quotes you can click to hear.

Each can be downloaded or printed on its own. After editing the detailed notes, use **Rewrite summary** to update the summary from your edits.

## Long meetings (up to 3 hours)

- Leave the live transcript off for long meetings: it uses up the free speech-to-text allowance.
- Processing after the meeting takes roughly half the meeting's length (about 1.5–1.75 hours for 3 hours). Keep the laptop plugged in and awake.
- A 3-hour meeting needs about 20–25 of the 200 free transcription requests per day.

## How accuracy is protected

- The transcript is written per speaking turn by Gemini and cross-checked against Whisper: lines where the two disagree, that look translated instead of transcribed, or that are unclear are marked for checking. Known Whisper hallucinations and text where no voice was detected are dropped.
- Roman Urdu conversion is checked: English words must survive unchanged and the consonant sounds must match the Urdu original. If not, the original script is kept.
- Every note must cite transcript lines with an exact quote; a mechanical check removes points whose quotes are not really in those lines.
- A second AI pass fact-checks every point against the cited lines; unsupported points are removed (visible under "removed", restorable), partial ones are flagged.
- A person reviews and approves before the notes are shared.

Data (recordings, voice samples, notes) stays in the `data/` folder on this laptop; for processing, audio is sent to Groq and Google Gemini.

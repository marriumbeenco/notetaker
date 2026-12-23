# Getting started with Notetaker

Notetaker records a meeting, works out who said what, writes the transcript as it was spoken (English as English, Urdu in Roman Urdu), and turns it into English notes. Every point in the notes links back to the exact words and audio it came from. It works for meetings in a room and for online calls such as Google Meet.

Setting it up takes about **30 minutes, once**: 10 minutes to get three free keys, and 10 to 15 minutes for the setup to download everything.

## What you need

- A Windows 10 or 11 laptop with **Google Chrome** (Microsoft Edge also works).
- About **4 GB** of free disk space.
- An internet connection.

## Step 1: Download Notetaker

1. Open the GitHub page you were invited to, and click the green **Code** button, then **Download ZIP**.
2. Right-click the downloaded ZIP and choose **Extract All…**. Put it somewhere permanent, for example `Documents\Notetaker`, not in Downloads.

## Step 2: Run the setup

1. Open the extracted folder and double-click **setup.bat**.
2. If Windows shows **"Windows protected your PC"**, click **More info**, then **Run anyway**. This appears for any file downloaded from the internet that isn't from a big publisher.
3. If it says Python 3.12 is missing, press **Y** to install it, or follow the link it shows.
4. Wait until it says **Done**. The long part is installing what the app needs.

At the end, a Notetaker icon appears on your Desktop and a settings file opens in Notepad. Leave Notepad open for Step 3.

## Step 3: Get your three free keys

Each key is a long code that lets Notetaker use a free online service. Paste each one into the settings file, straight after the `=` sign, with no spaces or quotes.

**1. Groq (turns speech into text)**
1. Go to https://console.groq.com and sign in (a Google account works).
2. Click **API Keys**, then **Create API Key**, give it any name, and copy it.
3. Paste it after `GROQ_API_KEY=`.

**2. Google AI Studio (writes the transcript and the notes)**
1. Go to https://aistudio.google.com and sign in with a Google account.
2. Click **Get API key**, then **Create API key**, and copy it.
3. Paste it after `GEMINI_API_KEY=`.

**3. Hugging Face (recognises voices)**
1. Create a free account at https://huggingface.co.
2. Go to https://huggingface.co/settings/tokens, click **Create new token**, choose **Read**, and copy it.
3. Paste it after `HF_TOKEN=`.
4. Open these two pages, fill in the short form on each, and click **Agree**. Without this, voice recognition won't work:
   - https://huggingface.co/pyannote/speaker-diarization-3.1
   - https://huggingface.co/pyannote/segmentation-3.0

Save the settings file (**Ctrl + S**) and close Notepad.

Your keys are private: don't share them or send them to anyone. If you closed Notepad too early, the settings file is called `.env` and is in the Notetaker folder. Open it with Notepad.

## Step 4: Start Notetaker

Double-click the **Notetaker** icon on your Desktop.
- The very first start takes a few minutes longer, because it downloads the voice-recognition models.
- Closing the window doesn't stop the app, so notes keep being processed. To stop it, use **Quit app** at the bottom left.

## Your first meeting

1. **New meeting:** choose **In this room** or **Online**, tick who is taking part, and press **Start recording**.
   - In a room, put the laptop in the middle of the table.
   - For an online call, join the call in Chrome first and wear headphones. Under **Which one are you?**, pick your own name. When Chrome asks what to share, choose the tab with the call and keep **Also share tab audio** switched on.
2. Press **End meeting**. Processing takes a few minutes, up to about half the meeting's length for long meetings.
3. **Review:** open the **Speakers** tab and name anyone shown as "Speaker 1" or "Speaker 2". With **remember** ticked, Notetaker recognises them by voice in later meetings.
4. Check any lines marked for checking, click a quote to hear that moment, then press **Approve notes**.

You don't need to record voice samples first. Naming people after their first meeting is enough.

## Good to know

- **Only record people who have agreed to it.**
- **Privacy:** your meetings, recordings and voices are stored only on your laptop, in the `data` folder. To be processed, the audio is sent to Groq and Google. Google's free plan may use what it receives to improve its products, so don't use Notetaker for meetings that must not leave your company.
- **Free limits:** the free keys are enough for a few long meetings a day. If a limit is reached, Notetaker tells you. Just try again later or the next day.
- **Google Drive copy (optional):** if you use Google Drive for desktop, add a line such as `MOM_BACKUP_DIR=G:\My Drive\Notetaker` to the settings file, and every meeting is copied there too.

## Updating

1. Download the new ZIP and extract it over your existing Notetaker folder, replacing the files.
2. Double-click **setup.bat** again.

Your meetings, voices and keys are kept.

## If something doesn't work

- **Notetaker doesn't start:** look at `logs\server.log` in the Notetaker folder for the reason.
- **"Port 8000 is in use":** restart the laptop.
- **No names or voices recognised:** check the Hugging Face token, and that you clicked **Agree** on both pages in Step 3.
- **Setup stopped with an error:** check your internet connection and run **setup.bat** again. It continues where it stopped.

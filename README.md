# Race Engineer

A race engineer that talks to you while you drive in F1 24, F1 25 or the original Assetto Corsa. Windows only.

- **Race:** live position, gaps, tyres, fuel and damage. Hold a key or wheel button and ask, like "how's my fuel?"
- **Coaching:** short tips just before a corner, like "brake 20 metres later" or "get on the throttle earlier". They come from
  your own fastest run through that corner, and start after two clean laps.
- **Review:** after a race, a track map and a list of corners where you lost and gained time, and why.
  Corners are counted from the start line and can differ from the official turn numbers.
- **Driving and setup (F1):** how you drive, and small setup changes to try. It checks if they made you faster.
- **Drivers:** everyone signs in with their own name and keeps their own settings, laps and reviews.

## Start

1. Install [Python 3.13](https://www.python.org/downloads/).
2. Double-click `start.bat`. The first start downloads the Python packages and about 500 MB of voice and speech models.
3. Add a driver, then press "Play a demo race" to hear it, or start your game.

Pick the game, language, voice, volume, talk button and what your engineer tells you in Settings.

## Game setup

- **F1 24 / F1 25:** Settings > Telemetry Settings: UDP Telemetry on, IP 127.0.0.1, port 20777, format 2024, 2025 or 2026.
- **Assetto Corsa:** nothing to set up. The game doesn't share gaps, other cars, weather or setups this way, so those parts are F1 only.

## Changing tyres by voice (F1)

The engineer can't control the game, but F1 has its own voice commands. Turn them on in the game's settings, then say
"set soft tyres", "set medium tyres", "set hard tyres", "set intermediates", "set full wets" or "box this lap".
The game uses other phrases in other languages. Ask your engineer for a tyre and it tells you the phrase.

## Smarter answers with Claude

Without a Claude API sign-in, questions get simple built-in answers. For real AI answers:

    ant auth login   # or set ANTHROPIC_API_KEY, ant CLI: https://platform.claude.com/docs/en/cli-sdks-libraries/cli/quickstart

API use is billed separately. Each question sends the current telemetry and your question as text; your voice is
transcribed on this PC. If the model declines a question, the API retries it on a fallback model.
Claude Opus 5.6 requires 30-day data retention.

## Your data

Drivers, settings, laps and reviews are in the `.race-engineer` folder in your Windows user folder, not in this project.
Passwords are stored as salted hashes. The login keeps drivers apart, but it doesn't encrypt the files: anyone who can
use your Windows account can open them. Forgot a password? It can't be recovered. Each driver has a folder in
`.race-engineer\drivers` with the name in `profile.json`. Delete that folder and add the driver again. This also deletes their laps.

## For developers

`config.json` holds the defaults for new drivers. Tests: `python -m unittest`

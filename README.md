# Race Engineer

A race engineer that talks to you while you drive, in F1, Assetto Corsa, RaceRoom, iRacing, Le Mans Ultimate, Forza, Gran Turismo 7
and more. Windows only.

- **Live:** position, gaps, tyres, fuel and damage. Hold a key or a button on your wheel or controller and ask, like "weather update",
  "setup" or "how's my fuel?" If it can't make out what you said, it takes the question that sounds the most like it.
- **Race, practice, qualifying and time trial:** in qualifying it calls lap and sector times, how far you are off P1, the time
  left and the drop zone. In time trial it compares you with your personal best and your rival. Restart a lap as often as you like.
- **Coaching:** short tips just before a corner, like "brake 20 metres later" or "get on the throttle earlier". They come from
  your own fastest run through that corner, and start after two clean laps.
- **Review:** after a session, a track map and a list of corners where you lost and gained time, and why.
  Corners are counted from the start line and can differ from the official turn numbers.
- **Driving and setup (F1 24 and F1 25):** how you drive, and small setup changes to try. It checks if they made you faster.
- **Records:** your best lap ever on every track, how far you've driven and whether you're getting faster. It tells you when
  you beat your record.
- **Overlay:** a small board on top of the game with your position, times and the last message. Press Overlay in the app and drag
  it where you like. It only shows when the game runs windowed or borderless.
- **Car radar:** only the cars, drawn on top of the game without a box around them. You see everyone within a second of you. Whoever
  chases you is green, then orange, and red when they're right there. Press Radar in the app and drag it where you like.
- **Attack and defend:** says when you're catching someone or someone is catching you, how much a lap and whose tyres are fresher. Just
  before a good place to pass it says attack, or defend if the car behind is close enough to try. It finds those places in your own laps.
- **Spotter:** "car left", "car right", "three wide" and "clear", a warning when a fast car comes up behind you, and who you passed
  or who passed you. These short calls cut in on whatever your engineer is saying.
  While you're fighting someone you only hear what you need right then; the rest waits until it's calm. The names need a game that shares them.
- **Online names:** your engineer uses what other players call themselves and says it like a name: `xX_F4stTurtle_Xx` is "Fast
  Turtle". In F1, someone without a name you can say, or who hides it, is called by their car number.
- **Pit stops (F1):** the game's own pit window, "box, box" on the right lap and again before the pit entry, where you'd come out,
  how long the stop took, and penalties you still have to serve. So you can silence the game's own engineer. In other games you hear
  what they share, like RaceRoom's pit window.
- **Flags:** yellow, blue, black and green, and the safety car from the moment it comes out until you can race again.
- **Race news (F1):** fastest laps, who's out, red flags and your reaction time at the start.
- **Team radio:** a beep before each message, or a real radio tone. Say "say that again", "be quiet" or "talk to me".
- **Share it:** save a review as a picture with your lap time, track map and corners.
- **On your phone:** your results, records and advice on an iPhone or Android phone. See [below](#on-your-phone).
- **Drivers:** everyone signs in with their own name and keeps their own settings, laps and reviews.

## Start

1. Download **`RaceEngineerSetup.exe`** from the [latest release](../../releases/latest) and run it. You need 64-bit Windows 10 or 11.
2. Windows may say "Windows protected your PC", because the app isn't signed with a paid certificate. Press "More info", then "Run anyway".
3. The first start downloads about 500 MB of voice and speech models.
4. Add a driver, then press "Play a demo race" to hear it, or start your game.

**Updates:** the app looks for a new version when it starts, and installs it only when you press Update. You can also look
yourself in Settings. Your drivers, laps and settings stay the same, also if you uninstall the app.

Pick the game, wheel, controller or keyboard, language, voice, volume, talk button and what your engineer tells you in Settings.
What you drive with changes the driving tips and the names of the buttons.

## Game setup

The app finds the running game by itself. Only Gran Turismo 7 has to be chosen in Settings.

| Game | What to do first | What the game doesn't share |
|---|---|---|
| F1 24, F1 25 | Settings > Telemetry Settings: UDP Telemetry on, IP 127.0.0.1, port 20777, format 2024, 2025 or 2026 | |
| F1 2020 to F1 23 | The same, with the format of that year | Setups. Gaps are worked out from where the cars are |
| Assetto Corsa | Nothing | Gaps, forecast, other cars |
| Assetto Corsa Competizione | Nothing | Gaps, tyre wear |
| Assetto Corsa EVO | Nothing | Tyre wear, forecast |
| RaceRoom | Nothing | Forecast |
| iRacing | Nothing | Tyre wear, damage, forecast, places on the map. The radar only knows left, right and how far ahead or behind |
| Le Mans Ultimate | Settings > Gameplay: Enable Plugins on, then restart the game | Forecast |
| rFactor 2 | Install the free [Shared Memory Map Plugin](https://github.com/TheIronWolfModding/rF2SharedMemoryMapPlugin) | Forecast |
| Automobilista 2, Project CARS 2 | Options > System: Shared Memory on "Project CARS 2" | Forecast |
| Forza Motorsport, Forza Horizon | Data Out on, IP 127.0.0.1, port 20777 | Gaps, damage, forecast, race length, other cars. Horizon also tyre wear and fuel |
| Gran Turismo 7 | PlayStation on the same network. Let the app through the Windows firewall if it asks | Gaps, tyre wear, damage, forecast, track names, your position during the race, other cars |
| DiRT Rally, DiRT 4, GRID | See below | Gaps, tyres, fuel, damage, forecast, other cars |

Forza and Gran Turismo 7 don't say how far round the lap you are. The app learns that on your first full lap, so coaching and reviews
start after it. The radar and the spotter need a game that shares where the other cars are. Without gaps, wear or a forecast your engineer says so when you ask, and never guesses.

For DiRT and GRID, open `Documents\My Games\<the game>\hardwaresettings\hardware_settings_config.xml` while the game is closed and
change the `udp` line to:

    <udp enabled="true" extradata="3" ip="127.0.0.1" port="20777" delay="1" />

Only F1 25 has been driven with this app in the real game. The others are tested with made-up races in the game's own data format, so
please open an issue if something looks wrong. Tyre limits outside F1 are estimates, and you can change them in Settings.

Games that don't share live data, like Need for Speed, The Crew and Mario Kart, can't work.

## Xbox and PlayStation

An Xbox and a PlayStation don't let an app like this run next to a game, so the thinking happens on your Windows PC. But you can race on the
console: F1 and Forza send their data over your network, and an Xbox can play your engineer's voice under the game.

1. In the app: Settings > Game, tick "I play F1 or Forza on an Xbox or PlayStation". It shows the address of your PC.
2. In F1: Settings > Telemetry Settings, UDP Telemetry on, UDP IP Address: the address of your PC, UDP Port: 20777. In Forza: Data Out with
   the same address and port.
3. If Windows asks, let Race Engineer through the firewall on private networks.

**Your engineer on the Xbox itself:**

1. In the app: Settings > Game, tick "Play my engineer through my Xbox, under the game". It shows an address that ends in `/radio`.
2. On the Xbox, get the free app VLC from the Microsoft Store, open a network stream and type that address. You hear a radio check.
3. Leave VLC playing, press the Xbox button and start your game.

The voice comes a second or two later than on the PC, also "car left" and "car right". If it stops when the game starts, try the free app
Screenbox, or listen on your phone. The radio is off until you turn it on. It has no code, so anyone on your network can listen to it.

Our own app for the Xbox, Race Engineer Radio, is in [xbox](xbox). It finds your PC by itself, so there's no address to type. It isn't in the
store yet, see [what it needs](xbox/STORE.md).

**Talk button (F1 23 and newer):** in the game's controls, put UDP Action 1 on a button. Hold it and speak to the microphone of the PC.

**On a PlayStation,** or if the Xbox gives you trouble: open the [phone page](#on-your-phone) and press Listen live. That's also the quickest one.

The overlay and the radar show on the PC's screen, not on your TV. Gran Turismo 7 on a PlayStation works too, see the table. The radio is
tested with VLC on a PC, not with a real console yet.

## On your phone

A page that you put on your home screen, so there's nothing to install from an app store:

1. In the app: Settings > Phone, tick "Show my results and advice on my phone". If Windows asks, let Race Engineer use your network.
2. Put your phone on the same Wi-Fi as the PC, scan the code with its camera and open the link.
3. In the phone's browser menu, choose Add to Home Screen.

It works while Race Engineer is open on the PC and you're signed in, and shows a new lap within a few seconds. Press Listen live to hear your
engineer on the phone; keep its screen on. The phone can only look and listen, not change anything. It's off until you turn it on, and nothing leaves your own network. The page isn't encrypted, so use it on a network you
trust: whoever has your code there can see your results and listen. "Make a new code" shuts out phones with the old one. If the page can't find your PC
any more, its address has probably changed: scan the code again. Not tested on a real phone yet, only at the size of one.

What happens to your data is in [PRIVACY.md](PRIVACY.md).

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

To run without installing, install [Python 3.13](https://www.python.org/downloads/) and double-click `start.bat`.

To release a new version: raise `VERSION` in `updates.py`, run the tests and `build.ps1`, commit and push, then

    gh release create v1.11 dist/RaceEngineerSetup.exe --title "Race Engineer 1.11" --notes "What's new"

Every installed app offers that release at its next start. The app checks the download against the SHA-256 that GitHub shows for it.

## Built with

The voice is [Kokoro](https://github.com/thewh1teagle/kokoro-onnx), which uses phonemizer and eSpeak NG (both GPLv3). The Dutch voices are from
[Piper](https://huggingface.co/rhasspy/piper-voices) (CC0). Speech recognition is
[faster-whisper](https://github.com/SYSTRAN/faster-whisper) (MIT). The window is [pywebview](https://pywebview.flowrl.com) (BSD), and the scan code comes
from [segno](https://github.com/heuer/segno) (BSD).

## Licence

[GPL-3.0](LICENSE): you may use, change and share it, as long as you share the source code of your version too.

This is a fan project. It isn't made or approved by the makers of any of these games, Formula 1 or the FIA. The app only reads the
data the games share themselves, and changes nothing in the game.

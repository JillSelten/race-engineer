# In the store

What to fill in at [Partner Center](https://partner.microsoft.com/dashboard) for Race Engineer Radio. The package comes from the
[Xbox app](../.github/workflows/xbox.yml) build: download `package` there and upload the `.msixupload` in it.

| Where | What |
|---|---|
| Kind of product | MSIX or PWA app |
| Name | Race Engineer Radio |
| Price | Free |
| Category | Music |
| Privacy policy | https://github.com/JillSelten/race-engineer/blob/main/PRIVACY.md |
| Website | https://github.com/JillSelten/race-engineer |
| Devices | Xbox only |
| Pictures | `pictures.ps1 <folder>` draws the tile, the box art and the poster. The build has the screenshots. |

After reserving the name, copy Name, Publisher and PublisherDisplayName from Product identity into `Package.appxmanifest`, or the store
refuses the package.

## Description

> Needs the free app Race Engineer on a Windows PC, on the same network as your Xbox. Get it at github.com/JillSelten/race-engineer.
>
> Hear your own race engineer through your Xbox while you race. Race Engineer on your PC watches your race and works out what you need to know:
> gaps, tyres, fuel, pit stops, flags, and when to attack or defend. This app plays its voice under your game.
>
> Open the app, wait for the radio check, press the Xbox button and start your game. It finds your PC by itself, and comes back by itself
> when the connection drops.
>
> No PC at hand? Press "Play a test message" to hear how your engineer sounds under your game.
>
> This is a fan-made app. It isn't connected to any game maker, racing series or team.

**Short description:** Plays the voice of Race Engineer on your PC while you race on your Xbox.

**What it does:** Finds your PC by itself. Keeps talking while you play. Comes back when the connection drops. A test message without a PC.

## Notes for the testers

> The app is a player for the voice of our free Windows app Race Engineer, which runs on a PC on the same network.
>
> Without a PC: open the app and press "Play a test message". It repeats a spoken message every ten seconds. Press the Xbox button and start a
> game or another app: the message goes on in the background. That is why the app uses backgroundMediaPlayback.
>
> With a PC: install RaceEngineerSetup.exe from github.com/JillSelten/race-engineer/releases/latest, make a driver, go to Settings, Game, and turn on
> "I play F1 or Forza on an Xbox or PlayStation" and "Play my engineer through my Xbox". Allow it on the private network. The Xbox app finds the PC
> within a few seconds. Press "Play a demo race" on the PC to hear the engineer without a game.
>
> internetClientServer and privateNetworkClientServer are only used to find that PC and to play its sound. The app doesn't use the internet.

# 07 — Assistant (Jarvis outside a lesson)

A household voice assistant: talk hands-free, get short spoken answers, see lists,
timers and documents on screen. Lessons stay in the companion seam (specs/02);
`start_lesson` hands over to it.

## Shape

```
browser mic --16 kHz PCM--> WS /ws/assistant --> Ear (wake word, end of speech)
                                             --> Whisper --> Assistant.run_turn
browser speaker <--/voice/tts-- sentences <----- say / tool / lists / document events
```

- `app/voice/ear.py`: openWakeWord "hey jarvis" and Silero VAD on onnxruntime.
- `app/api/ws/assistant.py`: one socket per device; the protocol is in its docstring.
  `dictate` mode only transcribes, which is how lessons listen.
- `app/seams/assistant/`: `brains` (Claude, local), `tools`, `store`, `services`,
  `speech` (sentences, claims), `lookups` (questions about the present: the server runs
  the read-only tool before the model speaks), `prompts`, and the turn loop in `__init__`.
- `frontend/src/lib/useJarvis.ts`: turn-taking. After he finishes speaking there is a
  short window to reply without the wake word; "Hey Jarvis" interrupts at any time.

## Rules

1. **Claims need evidence.** A sentence that says something was done is held until a
   tool backing it succeeded. Otherwise the model is told so once, and after that he
   says he hasn't done it.
2. **Children only get Claude.** The local model has its refusals removed. Without a
   working key a child hears a fixed line asking for a grown-up. Children also get
   strict search, no adult tools, and only authored or child-made library content.
3. **He proposes, people approve.** `propose_action` puts an approval card on the
   user's phone through llm-app. Nothing here restarts or runs anything itself.
4. **Outside text can't act.** After a web or library search, tools that leave
   something behind (memories, proposals) are refused for the rest of that turn.
5. **Reminders survive.** Each is claimed, announced, then confirmed by the device; an
   unconfirmed one is announced again.
6. **Audio is never stored or logged.**

## Division of labour with llm-app

llm-app stays the hub: approvals, routines, watches, the morning briefing, saved files
and the fleet status. AXON calls it (`services.py`) and copies none of it. AXON owns
voice, people, lists, reminders, documents and learning.

| Call site | Model | Bound |
|---|---|---|
| spoken turn | `model_assistant`, or local for adults | 4 tool rounds, 1 correction |
| document | `model_document`, or local for adults | 1 pass, in the background |

Both go through the cost meter and budget breaker.

## Profiles

The first profile must be an adult and can be created by whoever opens the page first,
so do that right after installing. After that only a signed-in adult adds people, and
`POST /auth/token` closes. Wrong PINs lock a profile, for longer each time.

## Phones and tablets

Browsers allow the microphone only on `localhost` or over https. Once, on the server:

```
sudo tailscale serve --bg --https=4111 http://127.0.0.1:4101   # the page
sudo tailscale serve --bg --https=4110 http://127.0.0.1:4100   # the API
```

Use `serve`, never `funnel`: that would put the sign-in page on the public internet.
Add `https://HOST.TAILNET.ts.net:4111` to `AXON_CORS_ORIGIN_REGEX`, recreate the api
container (`docker compose up -d api`; a restart doesn't read `.env`), and open that
address on a device with Tailscale. "Add to Home Screen" opens it full screen.

- While "Hey Jarvis" is on, the screen stays awake (`wakeLock.ts`). A locked or
  backgrounded phone doesn't listen: browsers don't allow it.
- The first tap unlocks sound; all speech uses that one audio element (`voice.ts`).

## Reminders on the phone

People page, "Send my reminders to Telegram". One adult at a time, since llm-app's bot
writes to one chat. Turning it on sends a test message and stays off if that fails.

- A reminder said aloud by an open Jarvis goes to the phone as well.
- One nobody confirmed within `AXON_PHONE_GRACE_S` goes to the phone alone. So does a
  timer; a timer that was announced doesn't.
- `workers/phone.py` sends from the `phone_messages` table, retries for
  `AXON_PHONE_GIVE_UP_H`, and deletes each row once sent. A crash at the wrong moment
  can send one twice, never lose it.
- The text passes through Telegram's servers.

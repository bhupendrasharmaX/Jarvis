# Android phone control

JARVIS controls an Android phone through **ADB** (Android Debug Bridge). ADB is free and part of
Google's Android SDK Platform-Tools. It works over a USB cable or over Wi-Fi on the same network.
Phone control is off until you turn it on.

iPhone is not supported. Apple does not allow this kind of control from a PC.

## 1. Install Platform-Tools on the PC

1. Download **SDK Platform-Tools for Windows** from
   <https://developer.android.com/tools/releases/platform-tools>.
2. Unzip it, for example to `C:\platform-tools`.
3. Either add that folder to `PATH`, or set `JARVIS_ADB_PATH` in `.env`:

```
JARVIS_PHONE_ENABLED=true
JARVIS_ADB_PATH=C:\platform-tools\adb.exe
```

`python -m app --validate` now reports `"phone": "adb ready"`.

## 2. Turn on USB debugging on the phone

1. Open **Settings → About phone** and tap **Build number** seven times. The phone tells you
   that developer options are on. On Xiaomi phones, tap **MIUI version** instead.
2. Open **Settings → System → Developer options** and turn on **USB debugging**.
3. Connect the USB cable. When the phone asks **Allow USB debugging?**, tick
   **Always allow from this computer** and tap **Allow**.

In JARVIS, run the **phone.devices** tool. Your phone appears with state `device`. The state
`unauthorized` means the phone is still waiting for you to allow it.

## 3. Optional: connect over Wi-Fi

On Android 11 or newer, with the phone and PC on the same Wi-Fi network:

1. In **Developer options**, turn on **Wireless debugging** and open it.
2. Tap **Pair device with pairing code**. Run **phone.pair** with the IP address, port and
   six-digit code shown on the phone:
   `{"host": "192.168.1.20", "port": 37123, "code": "123456"}`
3. Run **phone.connect** with the IP address and port shown on the main **Wireless debugging**
   screen. This port is different from the pairing port:
   `{"host": "192.168.1.20", "port": 41234}`

Only private local-network addresses are accepted.

If several phones are connected, set `JARVIS_PHONE_SERIAL` to the serial shown by
**phone.devices**.

## Tools

The easiest way is to ask in chat or by voice, for example "open WhatsApp on my phone". See
[chat and voice commands](COMMANDS.md). You can also open **Active Tasks → Single tool**, pick a
tool and enter its JSON arguments.

| Tool | Permission | Arguments example |
|---|---|---|
| `phone.devices` | Safe | `{}` |
| `phone.info` | Safe | `{}`: model, Android version, battery |
| `phone.apps` | Safe | `{}`: installed apps |
| `phone.open_app` | Approval | `{"app": "whatsapp"}` or `{"app": "com.whatsapp"}` |
| `phone.key` | Approval | `{"key": "volume_up"}`. Keys: home, back, volume_up, volume_down, mute, play_pause, next, previous, power, wake, sleep, recent_apps, enter |
| `phone.tap` | Approval | `{"x": 540, "y": 1200}` |
| `phone.contacts` | Approval | `{"name": "Mom"}` finds matching names and phone numbers. |
| `phone.draft` | Approval | `{"channel":"sms","number":"+15550102030","text":"Hello!"}` opens a draft. Use `whatsapp` for WhatsApp. |
| `phone.gesture` | Approval | `{"direction":"up"}` swipes relative to the detected screen size. |
| `phone.swipe` | Approval | `{"x1": 540, "y1": 1800, "x2": 540, "y2": 600}` |
| `phone.type` | Approval | `{"text": "hello"}`: types into the focused field, English characters only |
| `phone.open_url` | Approval | `{"url": "https://www.youtube.com"}` |
| `phone.dial` | Approval | `{"number": "+911234567890"}`: opens the dialer and you press **Call** yourself |
| `phone.screenshot` | Approval | `{}`: saved to `<profile>\phone\` |
| `phone.notifications` | Approval | `{}`: current notification titles and text |
| `phone.connect` | Approval | `{"host": "192.168.1.20", "port": 41234}` |
| `phone.pair` | Approval | `{"host": "192.168.1.20", "port": 37123, "code": "123456"}` |

Friendly app names: camera, chrome, contacts, gmail, instagram, maps, messages, phone, photos,
play store, settings, spotify, telegram, whatsapp, youtube. Phone makers sometimes use their own
package names, for example for the camera. Use **phone.apps** to find the exact name.

## Safety

- Every action that changes the phone or reveals private content asks for approval first and
  is written to the automation audit history.
- JARVIS never places calls or sends messages on its own. `phone.dial` only fills in the number.
- Commands run `adb` directly with fixed argument lists. Text, URLs and app names are validated
  and quoted before they reach the phone.
- Turn off **USB debugging** and **Wireless debugging** when you are not using them.

## Troubleshooting

| Message | Fix |
|---|---|
| adb was not found | Install Platform-Tools or set `JARVIS_ADB_PATH`. |
| No phone connected | Check the cable, try another USB port, or run `phone.connect` again. Wireless connections end when the phone sleeps for a long time or changes network. |
| Allow USB debugging on the phone's screen | Unlock the phone and accept the prompt. |
| Several phones are connected | Set `JARVIS_PHONE_SERIAL`. |
| The phone did not return a screenshot | Unlock the phone. Some banking apps block screenshots. |

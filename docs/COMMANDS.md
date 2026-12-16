# Chat and voice commands

Type or say a command and JARVIS runs it. For example: "open WhatsApp on my phone",
"phone volume up" or "what's my phone battery?". Anything that isn't a command is answered
as ordinary conversation.

Commands work in:

- **Desktop chat**: type a command, or dictate it with the microphone, then send.
- **Terminal chat** (`python -m app --chat`): JARVIS shows what it will do and asks `Allow? [y/N]`.
- **Voice** (`python -m app --voice`): say a command after `talk` or the wake word. JARVIS asks
  "Shall I…?" out loud and listens for about four seconds. Say **yes** or **haan** to allow it,
  or **no** or **nahi** to cancel. It speaks the result.

## How a request is understood

1. **Built-in phrases** are matched first. This works offline and needs no AI model.
2. If nothing matches but the request sounds like a command (it starts with a word like
   *open*, *call*, *play* or *show*, or mentions your phone), the **local** Ollama model may
   suggest one tool. The request never goes to a cloud service. The model can only pick from a
   fixed list of phone and PC tools. File, email, GitHub and calendar tools are never offered to it.
3. Otherwise the message goes to the normal conversation.

Every command runs through the same tool registry as **Active Tasks**. The arguments are
checked, actions that change something need your approval, and every attempt is recorded in
the automation audit history. If you deny the approval, nothing is sent.

## Example phrases

Phone commands need phone control set up first. See the [phone setup guide](PHONE_SETUP.md).

| You say | JARVIS does |
|---|---|
| open WhatsApp on my phone · phone pe whatsapp kholo · instagram khol do phone pe | Opens the app |
| open https://youtube.com on my phone | Opens the link |
| phone volume up · turn down the volume on my phone · phone ki awaaz kam karo | Volume |
| pause music on my phone · next song on phone · previous song on phone | Media keys |
| mute my phone · lock my phone · go home on my phone · go back on my phone | Buttons |
| what's my phone battery? · phone ki battery kitni hai | Model, Android version, battery |
| take a screenshot of my phone | Saves a screenshot |
| read my notifications | Reads current notifications |
| show my phone apps · is my phone connected | Lists apps or devices |
| call +91 98765 43210 · dial 100 | Opens the dialer. You press **Call** yourself. |
| call Mom · Mom ko call karo | Approve contact lookup. If several numbers match, reply with “call” and your chosen number. Approve opening the dialer, then press Call. |
| SMS +15550102030: Running late! | Review the filled-in SMS on the phone and press Send. |
| WhatsApp +15550102030: See you soon | Open a WhatsApp draft using the full international number. Press Send on the phone. |
| type Hello World on my phone | Types into the focused field |
| scroll down on my phone · tap 540, 1200 on my phone | Touch input |
| connect to my phone at 192.168.1.20:41234 | Wireless debugging connection |
| open notepad · open paint | Opens the Windows app |
| system info · what's running · what's on my clipboard · who am i | PC information |

Starting a request with "Jarvis", "please" or "can you", or ending it with "please" or "now",
doesn't change the result.

## Settings

```
JARVIS_COMMANDS_ENABLED=true   # set false to treat every message as conversation
JARVIS_SPEAK_COMMAND_RESULTS=false  # opt in to reading desktop replies aloud with Piper
JARVIS_AI_COMMANDS=true        # set false to use built-in phrases only
```

The model suggestion uses `JARVIS_LOCAL_MODEL`. Small models such as `llama3.2:1b` get some
phrases wrong. `llama3.2:3b` or `qwen2.5:3b` choose tools more reliably. When a suggestion
doesn't fit the tool, JARVIS answers as normal conversation instead.

## Limits

- Android must allow the debugging connection to read contacts. If it refuses, use a number.
- JARVIS doesn't send messages, place calls or make payments by itself.
- Typing supports English (ASCII) characters only.
- Spoken approval prompts are in English.

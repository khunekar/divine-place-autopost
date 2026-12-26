# Divine Place autopost

Telegram images or video -> full 9:16 -> Instagram carousel or reel. Runs on GitHub, so the laptop can be off.

**Set up or repair (same command):** `bash setup.sh`

**Daily use, in your Telegram bot:** send 2 to 10 images (carousel) or one video up to 20 MB (reel), then type the god name (`ganesh`). For a real photo or video, type `ganesh real` and the AI label is left off. To use your own caption, write it after the name.

| Send | What happens |
|---|---|
| `live on` / `live off` | Start / stop posting |
| `replies on` / `replies off` | Start / stop answering comments |
| `post now` | Post the next one at the next check |
| `status` | See what is waiting |
| `skip` | Remove the newest waiting post |
| `cancel` | Forget unfinished images |
| `retry` / `done` | Answer when a post had a problem |

Change carousel times (`post_times`), reel times (`reel_times`) and the store link in `config.json`, captions in `captions.json`, god replies in `gods.json` and buyer replies in `buyer_replies.json`, then run `bash setup.sh` again.
`ai_label: true` tells Instagram the images are AI-made. Keep it on for ChatGPT images.

Comments: buying words get the store link by DM (or "link in bio" if Instagram refuses the DM). God names get a random reply from that god's list. Complaints, questions and sad messages are sent to you in Telegram.

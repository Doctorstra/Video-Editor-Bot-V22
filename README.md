# Telegram Utility Studio · Video Editor Bot

A Telegram toolkit with video editing, file sharing, scoped search, group management and personal cloud transfers, plus button menus and cancellable jobs. Powered by Python, FFmpeg and MongoDB. Editing tools run in private chats.

## Telegram utility features

Open `/utilities` for the utility hub. Each user can connect their **own** Google Drive or MEGA account; accounts are never selected from a shared global remote.

| Feature | Commands | Behavior |
| --- | --- | --- |
| File sharing | Reply to a file: `/share [hours]`; `/unshare <token>` | Expiring Telegram deep links; only the creator can revoke. Anyone with a link can receive the file after required-channel checks. |
| Browser file links | Reply to a file with `/filelink [hours]`; `/unlink <token>` | Expiring download and playback links with byte-range support, when enabled. |
| Short URLs | `/shorten <https://url> [hours]`; `/unlink <token>` | Bot admins can create revocable redirects on the configured HTTPS hostname. |
| Batch sharing | `/sharebatch [hours]` → send files → `/done` | One revocable link delivers up to ten files or album items in message order. |
| Personal file library | Reply to a file: `/save`; `/search <keywords>`; `/forget <id>` | Personal files are visible only to their owner. No file download is needed for indexing/sharing. |
| Group/public catalog | Reply to a file: `/index` | Group admins index for their group. Bot admins using `/index` privately intentionally publish to the public catalog. |
| Search and autofilter | `/search <keywords>`; `/autofilter on`; `/indexfiles on` | Paginated filename/caption search; optional indexing of new group files. Group files require current membership when delivered privately. |
| Inline search | `@YourBot keywords` | Public catalog links only; personal and group libraries are excluded. Enable inline mode in BotFather. |
| Personal cloud connections | `/connect drive`; `/connect mega`; `/clouds`; `/disconnect drive\|mega` | Expiring HTTPS connection page. Google uses OAuth; MEGA login is submitted to the bot server through the web form. |
| Telegram → cloud | Reply to a file: `/upload drive` or `/upload mega` | Upload to your connected account’s `Telegram Utility` folder, with a unique filename. |
| Mirror | `/mirror https://example.org/file.mp4 drive` | Direct HTTP file → your connected cloud account. |
| Leech | `/leech https://example.org/file.zip` or `/leech drive <path>` | Direct file URL or one file from your own app cloud folder → Telegram. |
| Cloud files | `/cloudfiles drive\|mega` | First 20 files in the app folder, with paths usable by `/leech`. |
| URL redirect resolver | `/bypass <url>` | Resolve ordinary HTTP redirects with public-address checks. It does not defeat authentication, CAPTCHA, paywalls or DRM. |
| Accessible Telegram content | `/savecontent <Telegram message URL>` | Forward an unprotected message where both the user and bot have verified access. Protected/restricted saving is not implemented. |
| Support | `/support <message>`; reply to a file with `/support` | Sends only your explicit submission to the configured inbox. Admin replies use `/supportreply <ticket> <message>`. |
| Broadcast preferences | `/notifications [on or off]` | Turn operator announcements on or off. |
| Channel automation | Configured source and destination chat IDs | Index new unprotected channel media or forward new posts to a configured destination. |
| Discovery | `/youtube <query>`; `/ytplaylist <URL or ID>`; `/movie <title>` | Official YouTube or TMDB results and provider links, with operator configuration. |
| Calculator and IDs | `/calc (12 + 8) * 3`; `/id` | Bounded arithmetic and user, chat, file, or sticker IDs. |
| Text styles and donations | `/style mono Hello`; `/style wide Hello`; `/donate` | Style Latin text with Unicode or open the operator’s page when `DONATION_URL` is set. |

`/share` delivers in Telegram. `/filelink` opts into public HTTP delivery. File search covers media saved or indexed by this bot. The [reference coverage summary](#reference-projects) lists where integrations differ.

### Set up groups

Use the **Add to a group** button in `/utilities`. Make the bot a group administrator and grant the rights needed for the features you enable. Non-admin bots need privacy mode disabled to receive ordinary group text/files; making the bot an admin allows it to receive group messages.

`/grouphelp` lists group tools. Personal cloud accounts, video workflows and content saving stay in private chat, so a group cannot overwrite a user’s editing session.

- Moderation: reply to a member with `/ban`, `/unban`, `/kick`, `/mute [minutes]`, or `/unmute`. Use `/unban <user ID>` if the original message was deleted. The actor needs permission to restrict members. Administrators cannot be targeted.
- Messages: `/pin`, `/unpin`, `/purge` (reply within the last 100 message IDs). The actor must have the corresponding pin/delete right.
- Permissions: `/lock`, `/unlock` save and restore default group permissions. `/unmute` restores the group’s defaults rather than granting additional rights.
- Exact-text replies: use `/filter keyword | response` for text or reply to an unprotected file with `/filter keyword`. Use `/filters` to list rules and `/stopfilter keyword` to remove one.
- Search: `/autofilter on|off` and `/indexfiles on|off` are disabled until an admin enables them. `/index` manually indexes a replied file. Auto-indexing covers new messages, and autofilter only replies when it finds a match.
- Anti-flood: `/antiflood 6` allows six messages in ten seconds before deleting the next message and applying a five-minute mute; `/antiflood 0` disables it. Administrator messages are exempt.
- Welcomes: `/welcome Welcome {name} to {group}!`, `/welcome off`.
- Join controls: `/captcha on|off` applies a timed, five-minute restriction with a simple arithmetic check; the restriction expires automatically if unanswered. `/autoapprove on|off` approves new join requests. These modes are mutually exclusive. The bot needs restrict/invite rights. Auto-approval also requires the actor to have invite rights.
- `/groupinfo` shows group details; `/invite` creates a 24-hour invite (requires invite rights).

### Force channel subscription

Set `FORCE_SUB_CHANNELS` to comma-separated channel usernames/IDs and make the bot an administrator in each required channel. `FORCE_SUB_LINKS` supplies matching invite links, particularly for private channel IDs. Example:

```env
FORCE_SUB_CHANNELS=@your_updates,-1001234567890
FORCE_SUB_LINKS=https://t.me/your_updates,https://t.me/+YOUR_INVITE
```

Private commands and file delivery recheck membership. A **Check membership** button resumes a pending file share/search deep link after joining. Verification fails closed if Telegram cannot check a channel. Bot admins are exempt. Help, IDs, cancellation and disconnect remain available; group moderation is not blocked by this private-chat gate. Inline search returns only public links and retrieval is checked privately.

Group admins with permission to restrict members can use `/forcesub @channel` for an individual group’s catalog. For a private channel, use `/forcesub -100… https://t.me/+invite`. The bot needs channel administrator access. This setting applies to group searches, pagination, and group-catalog file delivery. Disable it with `/forcesub off`.

### Configure optional web links, channels, support and discovery

For browser links, set `PUBLIC_BASE_URL` to your HTTPS origin, enable `ENABLE_WEB_LINKS=True`, and reverse-proxy the origin to `WEB_HOST:WEB_PORT`. Use the same proxy arrangement described below for cloud accounts. Web links alone do not require rclone or a cloud encryption key.

- Reply to an unprotected file in private chat with `/filelink 24`. Anyone with the link can use it until expiry or revocation. The download and watch routes share one revocation token.
- Playback supports browser-compatible MP4, WebM, common images and audio. Other formats are delivered as attachments. The server downloads to temporary storage for each HTTP request and then serves the requested byte range. `WEB_LINK_TRANSFERS` limits concurrent requests. The Telegram input limit still applies.
- The HTTP file routes are disabled when global `FORCE_SUB_CHANNELS` is configured. Use `/share` for files that require a Telegram identity.
- Bot admins can use `/shorten https://example.org/page 24` to shorten HTTPS destinations. `/unlink <token>` revokes only links created by the caller. Keep capability paths out of reverse proxy access logs.

Add the bot to authorized source and destination chats before setting these options. Public catalog sources make their indexed media available in search and inline mode, so use channels whose files you intend to publish.

```env
PUBLIC_CATALOG_CHANNELS=-1001111111111
CHANNEL_FORWARD_ROUTES={"-1002222222222":-1003333333333}
SUPPORT_CHAT_ID=-1004444444444
```

Channel automation starts with new posts. It skips Telegram-protected posts, and forwarding skips already-forwarded posts to prevent loops. Give the bot posting permission in each destination. Support uses a private inbox and seven-day ticket references. Add the bot to the inbox and put the operators in `ADMIN_IDS`. The user starts the exchange with `/support`, then admins reply with `/supportreply <ticket> <message>` from that inbox.

For discovery, set `YOUTUBE_API_KEY` for the [YouTube Data API](https://developers.google.com/youtube/data/reference/rest/v3/search/list). `/ytplaylist` shows the first ten entries in a public playlist and links to the full list. For movie discovery, set `TMDB_READ_TOKEN` and point `TMDB_LOGO_PATH` to an [approved TMDB logo](https://www.themoviedb.org/about/logos-attribution) readable by the bot process. Provider links open the result on YouTube or TMDB. Live lookups depend on credentials and provider quotas.

### Enable personal Google Drive and MEGA accounts

Cloud connections need additional server configuration. The bot runs without cloud configuration, and explains missing setup when `/connect` is used.

1. Install `rclone` alongside FFmpeg (included in the Dockerfile).
2. Generate an encryption key and store it in `.env`. Back it up securely; changing/loss of the key requires reconnecting all accounts.
3. Set `PUBLIC_BASE_URL=https://bot.example.org`. Reverse-proxy HTTPS to the portal listening on `WEB_HOST:WEB_PORT` (default `127.0.0.1:8080`). Use a dedicated origin without a path. In Docker Compose set `WEB_HOST=0.0.0.0`; the host port is published only on `127.0.0.1` for your reverse proxy.
4. For Drive, create a Google OAuth **Web application** client, enable the Drive API, and set its authorized redirect URI to `https://bot.example.org/oauth/callback`. Add the client ID/secret to `.env`. Configure the Google consent screen and test users/publishing for your deployment.
5. Each Telegram user runs `/connect drive` or `/connect mega`, opens their own 10-minute, one-use link, and completes the connection. `/id` lets them verify the user ID shown on the page.

```bash
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

```env
PUBLIC_BASE_URL=https://bot.example.org
WEB_HOST=127.0.0.1
WEB_PORT=8080
CLOUD_ENCRYPTION_KEY=YOUR_GENERATED_KEY
GOOGLE_CLIENT_ID=YOUR_WEB_CLIENT_ID
GOOGLE_CLIENT_SECRET=YOUR_WEB_CLIENT_SECRET
```

Google authorization requests only `drive.file`, giving the app access to files it creates or is explicitly granted, not a general Drive browser. Transfers and listings stay under the app’s `Telegram Utility` folder. MEGA users submit their login on the HTTPS page; the bot operator controls that server and can decrypt credentials with the configured key. MEGA 2FA codes are short-lived; rclone logins for later jobs may require reconnecting with a fresh code. No passwords are requested in Telegram messages.

Connections are encrypted in MongoDB. Temporary rclone configurations are owner-only files and deleted after use. OAuth state is expiring, one-use, and bound to the initiating browser. Provider errors, credentials and account-portal request URLs are excluded from logs. Configure your **reverse proxy** to avoid logging `/connect/*` and `/oauth/*` URLs too, since they contain bearer/OAuth tokens. `/disconnect` removes the stored connection; revoke Google permissions separately in your Google account if needed. Provider quotas, OAuth testing-mode expiry and Telegram size limits still apply. Cancellation stops local transfer work, but cannot guarantee removal of an upload already accepted by a cloud provider.

Cloud transfer tests mock provider calls. End-to-end Drive/MEGA uploads require your live OAuth setup and each user’s connected account; they have not been exercised with real credentials in this workspace.

### Reference projects

The table shows which features from the reference projects are available in this deployment.

| Reference feature family | What the bot supports | Remaining gaps |
| --- | --- | --- |
| Video edit, encode, compress, rename and streams | Format and resolution choices, compression, trim, screenshots, fast and normalized merge, watermark placement and size, custom captions, audio selection and MP3/FLAC/WAV export, text subtitles | Automatic transcription and image-based subtitles |
| Archive tools | Create ZIP/TAR, list entries, extract a single path or the full archive | RAR/7z, encryption and passwords |
| File-to-link and shorteners | Telegram links for single files or batches, optional browser downloads/playback, admin HTTPS short links | Large-file MTProto chunk streaming, external shortener dashboards, ad/CAPTCHA or paywall bypass |
| Catalogs and search | Personal/group/public media search, channel ingestion, public inline results, exact text and media filters, optional YouTube and movie lookup | Historical channel backfills, global Telegram message search, anime catalogs, playlist downloading |
| Group managers and bots | Ban/mute/kick, pin/purge/lock, welcomes, anti-flood, join CAPTCHA, approvals, private and group-catalog channel checks, forwarding, support tickets and broadcast opt-out | Full moderation-suite parity, advanced CAPTCHA variants, group backup/import, force-subscribe that restricts unrelated group messages |
| Cloud and mirror/leech | Personal Drive and MEGA connections, Telegram uploads, direct HTTP transfers, cloud-folder list and retrieval | Public MEGA share imports, TeraBox, Streamtape/Doodstream/Telegraph, shared drives, torrents and magnet links |
| Account and protected-content tools | Access-checked forwarding of messages Telegram permits | Session-string issuance, protected-content copying, phone lookups and DRM extraction |
| Standalone apps and utilities | Calculator, Telegram and sticker IDs, two Unicode styles, operator donation link | The Monica CRM, Pyrogram framework, built-in payment processing and the full collection of font styles |

Provider setup follows the official [Google OAuth web flow](https://developers.google.com/identity/protocols/oauth2/web-server), [rclone Drive](https://rclone.org/drive/) and [rclone MEGA](https://rclone.org/mega/) documentation. Telegram [forwarding restrictions](https://core.telegram.org/bots/api#forwardmessage) remain enforced.

## What’s improved

- **Send a video first** and choose a tool, or choose a command and follow the prompts.
- **Working choices:** Fast/HEVC compression and MP4/MKV/MOV/AVI conversion.
- **More editing tools:** resize to 480p/720p/1080p, rotate, mute, replace audio, and add switchable subtitles.
- **Complete workflows:** merging, watermarking, embedded subtitle extraction, ZIP/TAR creation and extraction, and direct URL downloads.
- **Job controls:** `/status`, `/cancel`, queue stages, configurable concurrency and timeouts.
- **Saved preferences:** default compression selection and delivery as playable video or document.
- **Useful results:** compression size comparisons, readable media details, completed-job counts and recent tools.
- **Reliable file handling:** separate workspaces per job, cleanup after success/failure/cancellation, validated filenames, size limits, and bounded archive extraction.
- **Explicit thumbnails:** photos only become permanent thumbnails after `/set_thumbnail`; saved images are resized and used on future uploads.

## Setup

Requires Python 3.11+, FFmpeg (including ffprobe), MongoDB, and a Telegram bot token from [BotFather](https://t.me/botfather). API_ID and API_HASH are not required: this app uses the Bot API.

### Docker Compose

From this project directory:

```bash
cp .env.example .env
# Set BOT_TOKEN and any optional settings in .env
docker compose up -d --build
docker compose logs -f bot
```

MongoDB is provided by the Compose configuration. The bot connects to it automatically.

### Run locally

Install FFmpeg with your platform’s package manager and start MongoDB, then:

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
cp .env.example .env
# Set BOT_TOKEN and MONGODB_URI in .env
python test_setup.py
python bot.py
```

The bot checks MongoDB and FFmpeg on startup. Invalid database connections stop startup instead of leaving a partially working bot.

## Using the bot

1. Open a private chat with your bot and send `/start`.
2. Send a video, including a video sent as a document.
3. Tap a tool. Select an option or provide the requested text.
4. Receive the result in Telegram. Use `/status` during processing, or `/cancel` to stop.

Use **More video tools**, **Files & archives**, or **Telegram utilities** in `/menu` to find additional actions. The Telegram command menu shows shortcuts for the current chat type.

You can start with a command and send the file afterwards. If you send a video before choosing a setting, the bot keeps it ready. A merge, archive, or share batch that already contains files stays active until you finish or cancel it. Use `/status` to see what the bot is waiting for and to find the current Cancel button.

Send a ZIP or TAR first for direct access to its tools. After **Archive contents** lists the file paths, use `/extract <path>` without uploading the archive again.

If Telegram rejects a media preview, the bot tries delivering the result as a document. After a network interruption, check the chat for the result before retrying.

### Commands

| Command | Purpose / example |
| --- | --- |
| `/menu`, `/help` | Tool menu and usage guide |
| `/status`, `/cancel` | Check or cancel the current workflow |
| `/settings` | Save compression and delivery preferences |
| `/compress [fast\|hevc]` | Choose compression mode |
| `/trim 10 30` | Start at 10 seconds, keep 30 seconds |
| `/merge [normalize]` | Send videos in order, then `/done`. Use `normalize` for clips with different formats, dimensions, frame rates, or audio layouts. |
| `/rename holiday.mp4` | Rename without converting; returned as a document |
| `/encode [mp4\|mkv\|mov\|avi]` | Convert output container |
| `/resize [480\|720\|1080]` | Maximum height; keeps aspect ratio, never upscales |
| `/rotate [90\|180\|270]` | Rotate clockwise |
| `/mute` | Remove audio tracks |
| `/screenshot 00:00:05` | Capture one frame |
| `/metadata` | Duration, size, bitrate, resolution, codecs and numbered tracks |
| `/extract_audio [track] [mp3\|flac\|wav]` | Extract a track. Use `/metadata` for track numbers, then try `/extract_audio 2 flac` without sending the video again. |
| `/extract_subs [track]` | Extract an embedded text subtitle track as SRT. Defaults to track 1. |
| `/add_audio` | Send audio, then video; replaces audio, ends at the shorter track |
| `/add_subs` | Send SRT/VTT, then video; adds switchable subtitles |
| `/add_watermark [position] [size]` | Use a corner or the center. Size limits the image to 5–80% of each frame dimension. Example: `/add_watermark top-left 25`. |
| `/archive [zip\|tar]` | Send files, then `/done` |
| `/archive_list` | Show file paths in an uploaded ZIP/TAR archive |
| `/extract [path]` | Extract ZIP, TAR, TAR.GZ or TGZ. Supply a path to extract one file. |
| `/caption <template>`, `/caption off` | Set or reset an editor output caption with `{filename}`, `{size}` and `{tool}` placeholders |
| `/download <url>` | Download a public direct HTTP/HTTPS file URL |
| `/set_thumbnail` | Send an image to save as the permanent thumbnail |
| `/show_thumbnail`, `/delete_thumbnail` | View or remove saved thumbnail |
| `/stats`, `/storage` | Activity, recent tools, limits and bytes processed |
| `/about` | Bot information |
| `/broadcast <message>` | Admin: send plain-text message to registered users |
| `/stats_all` | Admin: user count and job capacity |

Times accept seconds, MM:SS or HH:MM:SS, including fractional seconds (`1.5`). With no command arguments, the bot asks for the values or shows buttons.

### Examples

**Merge clips:** `/merge` → send clips in playback order → `/done`. Videos must have matching codecs, dimensions and audio layouts. Use `/merge normalize` for mismatched clips. It fits each clip to the first clip’s aspect ratio on a canvas capped at 720p in either orientation, padding as needed and adding silence for clips without audio.

**Add a watermark:** Open **Watermark** in the video menu and pick a position, or use `/add_watermark top-left`. Then send a PNG/JPG and your video. If you already sent a video before selecting this tool, it is used after you send the watermark.

**Create an archive:** `/archive zip` → send files → `/done`. Entries receive numbered prefixes so duplicate names are preserved.

**Save defaults:** `/settings` → choose Fast/HEVC and video/document delivery. Compression is visibly preselected in the mode chooser. Converted non-MP4 files and renamed files are always delivered as documents.

## Limits and configuration

`.env.example` documents all settings. Common options:

| Setting | Default | Meaning |
| --- | --- | --- |
| `MAX_FILE_SIZE` | `20` | File limit in MB; also combined merge/archive input size |
| `MAX_BATCH_FILES` | `10` | Maximum files per merge/archive batch |
| `MAX_CONCURRENT_JOBS` | `2` | Number of media jobs running at once |
| `JOB_TIMEOUT` | `1800` | Processing timeout in seconds, excluding time waiting in queue |
| `MAX_ARCHIVE_FILES` | `100` | Maximum entries in an extracted archive |
| `ADMIN_IDS` | empty | Comma-separated Telegram user IDs |
| `ENABLE_BROADCAST` | `True` | Enable admin broadcasts |
| `ENABLE_URL_UPLOAD` | `True` | Enable direct URL downloads |
| `ENABLE_WATERMARK` | `True` | Enable watermarking |
| `ENABLE_WEB_LINKS` | `False` | Enable expiring HTTP file links and admin short URLs |
| `WEB_LINK_TRANSFERS` | `2` | Max simultaneous browser file requests |

The hosted [Telegram Bot API](https://core.telegram.org/bots/api#getfile) limits file downloads to 20 MB. Cloud uploads are capped at 50 MB. The bot applies the lower of the configured limit and the relevant API limit before processing/uploading. Oversized results produce a clear error. The extraction limit applies to the total uncompressed size as well as each file. `/storage` reports lifetime bytes processed, not a disk quota.

For larger files, run a [local Bot API server](https://core.telegram.org/bots/api#using-a-local-bot-api-server), set `LOCAL_BOT_API=True`, configure `BOT_API_URL` and `BOT_FILE_URL`, and raise `MAX_FILE_SIZE` (up to 2000 MB). The API server's local file paths must be accessible to the bot process, for example through a shared volume. Merely changing the size setting does not increase the cloud API limits.

## Supported scope

- Subtitle extraction needs an existing embedded **text** track. OCR, speech transcription and image-based subtitles are unsupported.
- Compression can make an already efficient source larger; the result reports the actual size change.
- Downloads support direct files, not website pages or protected/DRM streaming services. Downloads stream to disk and reject private/local addresses, unsafe redirects and oversized responses.
- ZIP/TAR extraction rejects traversal paths, links, duplicate entries and oversized expansions. RAR is not supported in this build.
- `/share` and `/generate_link` create Telegram deep links. Opt-in `/filelink` serves files through the bot’s HTTPS origin with its own expiring token.
- Workflow prompts and queued/running jobs are in memory and do not resume after a restart. Preferences, thumbnails and usage statistics are stored in MongoDB. Temporary files are removed on normal completion, errors, cancellation and graceful shutdown; a forced process kill may leave a job directory for manual removal.
- MTProto session-string imports and arbitrary restricted-content copying are not used by these features.

## Verify setup

Run `python test_setup.py` to check dependencies, FFmpeg, and configuration. Starting the bot also verifies its MongoDB connection. Once running, send `/start` in a private Telegram chat, then try an edit with a short video. Verify optional integrations after adding their credentials.

## Project layout

```text
bot.py                       Application setup, commands and private-chat routing
config.py                    Environment configuration and limits
database.py                  Users, preferences, thumbnails and job statistics
handlers/workflows.py        Shared guided workflows and background job lifecycle
handlers/ui.py               Menus, tool descriptions and option keyboards
handlers/*_handlers.py       Command, callback, thumbnail and archive adapters
utils/video_utils.py         Asynchronous FFmpeg operations
utils/process_utils.py       Cancellable subprocess execution
utils/archive_utils.py       Bounded ZIP/TAR creation and extraction
utils/download_utils.py      Bounded public HTTP downloads
utils/validation.py          Filename, time and archive-path validation
handlers/features.py         Group-aware routing and utility command registry
handlers/library_handlers.py Scoped indexing, search and expiring file shares
handlers/group_handlers.py   Moderation, filters and opt-in join controls
handlers/cloud_handlers.py   Personal cloud connection commands and transfer jobs
services/account_portal.py   HTTPS-proxied OAuth and MEGA connection pages
services/cloud.py            Temporary per-user rclone remotes
services/web_links.py        Revocable HTTP file delivery and short URLs
handlers/channel_handlers.py Configured catalog and forward routes
handlers/support_handlers.py Explicit support tickets and notifications
handlers/discovery_handlers.py YouTube and TMDB catalog lookups
```

Licensed under the [Apache License 2.0](LICENSE).

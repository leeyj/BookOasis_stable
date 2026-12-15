---
title: "Admin Guide"
project: "BookOasis"
category: "guide"
date: 2026-06-22
tags: [admin, guide, management]
---

# 👑 BookOasis Administrator Guide

This document is a dedicated manual for Administrators to manage and optimize the BookOasis system.

---

## 1. Account Hierarchy & Privilege Isolation

BookOasis supports a multi-user environment where access scopes are isolated based on account levels.

| Account Role | Accessible Areas | Description |
| :--- | :--- | :--- |
| **Admin** | Entire system (Dashboard, Viewer, Settings, Scanner Control, User Management) | The highest-level account capable of controlling the system's physical resources and all detailed settings. |
| **User** | Viewing book lists and reading on the media viewer | Can only consume content and cannot access admin menus such as settings or scanner controls. |

> [!WARNING]
> For Adult Libraries containing adult comics/novels, only accounts with the **'Is Adult'** flag set to True (`1`) are permitted to access and view them.

---

## 2. User Management (Users Tab)

Administrators can control system access privileges via the **[Settings Icon ⚙️] -> [User Management]** tab.

### ① Registering Users
* Enter the Username and Password for the new user, check their Role (Admin/User) and Adult Status (Is Adult), and then register.
* Passwords are securely hashed before being stored in the database.

### ② Deleting Users
* You can instantly revoke privileges by clicking the 'Delete' button on the right side of the registered user list.
* Self-deletion (for the currently logged-in admin account) is prohibited to prevent accidental loss of system management privileges.

### ③ Category-specific Permission Control (Permissions Tab)
* Administrators can individually control the library categories that specific users can access through the **[Settings Icon ⚙️] -> [Permissions Management]** tab.
* A grid-style table displays all users mapped against the available categories. Toggling the switches on or off instantly grants or revokes access to the corresponding library.
* Regular users (User role) will only see series and books from categories for which they have been granted access (`has_access = 1`) on the main dashboard, sidebar, and OPDS clients.

---

## 3. Library (Category) Setup

A Library is a unit that binds books in a physical directory to a specific library category on the Web UI.

### ① Add Category Fields
Each library (general, adult, audiobook, video) keeps its own categories. To add an adult category, switch to the adult library first (it is only visible to accounts with adult access).
* **Category name / Parent group**: the name shown in the sidebar, and the virtual group it sits in (or ungrouped).
* **Property (optional)**: a value that classifies the category. Plugins can use it, and some properties change how scans work.
  * Built-in properties: manga · novel · book · magazine · **webtoon** (audiobook library: **music**). Built-ins can be renamed but not deleted.
  * **webtoon**: episodes share the series cover (the folder's kavita.yaml or series.json image, etc.). Episodes without a cover get one from the same folder at the end of each scan and when you switch the property to webtoon (no file downloads).
  * **music** (audiobooks): scans and plays the category in music mode (folder = album, track tags shown).
  * Use **[Manage properties]** to add properties for this install only (properties in use can't be deleted).
* **Server physical path**: absolute path to the book files on the server (e.g. `D:\Manga`, `/home/user/books`). Press Enter to add several paths to one category; [Browse] lets you pick a server folder.
* **Remote / advanced**
  * **Remote drive (VFS mount / rclone, etc.)**: check this for Google Drive or other remote storage mounted with rclone. Scans then skip page-offset analysis inside archives and leave it to the Lazy-Scanner, to keep network load down.
  * **Rclone RC API address**: used to refresh the rclone VFS cache before a scan. Fill it in if any path is remote. Whether to refresh before each scan is set in the **per-category scan settings on the Schedule tab**.
* **Display**: hide this category's covers, hide titles (covers only, title on hover), cover aspect ratio (default 4:3 · wide 16:9 · square 1:1).

### ② Deleting and moving categories
* **Delete**: the category leaves the list at once, and a 'category delete' job in the scan queue removes its book records in batches. It resumes after a server restart. EPUB bookmarks, annotations, collection entries, KOReader sync and pre-generated TTS audio are removed too. Files on disk are never deleted.
* **Move between general and adult**: right-click the category in the sidebar → **Move to adult / Move to general**. A 'category move' job in the scan queue does the work, and the category then appears under **Ungrouped** in the target library. Reading progress, bookmarks, annotations and KOReader sync move with it; it is removed from collections, and pre-generated TTS audio is deleted.

---

## 4. Library Scanner Control

The Scanner is the core engine that synchronizes the file system and database through a queue-backed background worker process.

* **Scan All**: Integrates and executes the addition of new books, path movements, and removal of deleted books in the specified library.
* **Covers Only**: Skips metadata parsing or offset extraction and targets only missing or corrupted cover images (Cover) for rapid extraction/generation.
* **Cancel**: If you press the 'Cancel' button while a scan task is running, the scanner safely finishes processing up to the current folder unit and then voluntarily terminates the task.
* **Checkpoint Mechanism**: Even if an error or forced termination occurs during a scan, the records of already completed folders remain intact in `scanner_progress`, so the next scan will automatically resume from the remaining parts.

### ① Scan Ignore Patterns & .bookoasisignore Setup
You can exclude specific files or directories from being scanned, such as Synology NAS thumbnail folders (`@eaDir/`), recycle bins (`#recycle/`), or temporary files (`*.tmp`, `*.sample.cbz`).

* **Global Ignore Patterns (Admin Settings)**:
  - Enter patterns line by line under **[Settings ⚙️] -> [General Settings] -> "Scan Ignore Patterns"**.
  - **Directory Patterns**: Must end with `/` (e.g., `@eaDir/`, `#recycle/`, `.git/`, `.svn/`).
  - **File Patterns**: Enter filenames with wildcards (e.g., `*.tmp`, `*.sample.cbz`, `Thumbs.db`, `.DS_Store`, `desktop.ini`).
* **Per-Folder Custom Setup (`.bookoasisignore`)**:
  - Place a `.bookoasisignore` file inside a specific directory to apply custom ignore rules to that folder and its subdirectories.
* **Scan Logs & Trash Synchronization**:
  - Excluded directories are immediately blocked from physical subfolder traversal and explicitly logged in `media_server.log` (`[Scanner-Ignore]`).
  - Previously registered items that become ignored are safely moved to the Trash (Soft Delete).

---

## 5. System and Plugin Setup

### ① Metadata Plugins (Naver Book, etc.)
* **Dynamic API Key Registration**: Through the latest plugin architecture, you can easily turn on/off various external book info integration plugins like Naver Book, Google Books, etc., and manage API keys dynamically from the settings tab.
* Activated plugins will appear as selection options during manual metadata searches on individual book detail modals, allowing you to merge accurate metadata (author, publisher, description, high-quality cover, etc.) with a single click.

### ② System Scroll and Thumbnail Specification Settings
* **Thumbnail Width and Scroll Caching**: You can dynamically adjust the thumbnail resolution specifications from the settings tab to optimize performance.

---

## 6. Scan Error Reports

During a scan, damaged compressed files (Bad Zip File), corrupted images, or unreadable file info due to permission issues are not deleted or omitted but are archived in the **[Scan Error Report]**.

* Administrators can view the error reports to pinpoint exactly which files are broken on the physical drive. After resolving the issues, they can initialize the list by 'Deleting All' reports.
* The same errors also appear as **problem cards** in the top 🔔 notifications (section 11); a card clears itself when the next scan finds the file healthy. Reports are kept alongside for now.

---

## 7. Adding Custom Fonts (User Fonts)

You can add custom fonts to be used in the web viewer (TXT/EPUB).

* **Supported Formats**: `.ttf`, `.otf`, `.woff`, `.woff2`
* **How to Add**:
  1. Go to the `static/fonts/custom/` folder inside your server installation path (create it if it doesn't exist).
  2. Copy your font files into the directory above.
  3. Connect to BookOasis in your browser, open the reader, click font settings (A), and select your font from the dropdown list.

---

## 8. Database Administration & MariaDB Migration

BookOasis officially supports **MariaDB / MySQL Enterprise Mode** alongside built-in SQLite.

### ① SQLite vs MariaDB Selection Guide
* **SQLite (Default)**: Embedded single-file DB. No installation required. Ideal for small-scale & single-user environments.
* **MariaDB / MySQL (Recommended)**: Eliminates disk lock bottlenecks and corruption risks in high-concurrency / large library (tens to hundreds of thousands of books) setups.

### ② MariaDB Setup (.env)
```env
DB_ENGINE=mariadb
MARIADB_HOST=127.0.0.1
MARIADB_PORT=3306
MARIADB_USER=bookoasis
MARIADB_PASSWORD=your_mariadb_password
MARIADB_DATABASE_PREFIX=media_   # DB name = prefix + general/adult/audiobook/video
```

### ③ SQLite -> MariaDB One-Click Migration Tool
Migrate all existing SQLite data (metadata, reading history, user permissions) to MariaDB with zero data loss:
```bash
python tools/migrator_sqlite_to_mariadb.py
```
* **How to Add**:
  1. Navigate to the `static/fonts/custom/` directory within your server's installation path. (Create the directory if it does not exist.)
  2. Upload (or copy) your font files into this directory.
  3. Access BookOasis in your browser, open the viewer, and check the font selection dropdown. The newly added fonts will automatically appear in the list.

### ④ MariaDB Performance Tuning: innodb_buffer_pool_size
The official MariaDB image defaults `innodb_buffer_pool_size` to just **128MB**. As your library grows (tens of thousands of books or more), a buffer pool smaller than your actual data size forces repeated disk I/O on every query, causing statistics/diagnostic queries to become abnormally slow.

* **Recommended value**: Set it to at least the combined size of `media_general` + `media_adult` + `media_audiobook`, within your available RAM (`docker-compose.mariadb.yml` defaults to `2G`).
* **Docker Compose deployments**: For large libraries needing more than the `2G` default, don't edit `docker-compose.mariadb.yml` directly — copy `docker-compose.override.mariadb.example.yml` as an override instead. (See the "MariaDB + Redis Combo Mode" section of the installation guide.)
* **Native (non-Docker) MariaDB**: Add the following to the `[mysqld]` section of `/etc/mysql/mariadb.conf.d/50-server.cnf` (path may vary by distro), then restart with `systemctl restart mariadb`:
  ```ini
  innodb_buffer_pool_size = 2G
  ```
* **Verify**:
  ```sql
  SHOW VARIABLES LIKE 'innodb_buffer_pool_size';
  ```

---

## 9. rclone VFS Mount Tuning (Google Drive & other remote libraries)

When a library's physical path is a remote drive (Google Drive, etc.) mounted via rclone VFS, the **rclone mount options** — separate from BookOasis's own offset-based page streaming — drive a large part of perceived loading speed. With `--vfs-cache-mode full`, rclone caches files locally as sparse files and fetches only the accessed portion from the remote in chunks; if that chunk size is smaller than your typical book file, reading through a single book can trigger a fresh remote fetch every time you cross a chunk boundary.

### ① Chunk doubling and perceived loading
rclone starts at `--vfs-read-chunk-size` (default 128M; a common custom value is 32M) and doubles the chunk size on every subsequent read past the current chunk (up to `--vfs-read-chunk-size-limit`), issuing a new remote Range request each time. For example, reading a 150–200MB comic archive start to finish with a 32M starting chunk:

```
32M → +64M (cumulative 96M) → +128M (cumulative 224M, covers to EOF)
```

That's **3 separate remote requests**, each one showing up to the user as "loading again" mid-read.

### ② Recommended setting
* First check your library's typical file size distribution (e.g. most manga/webtoon zips being in the 100–200MB range).
* Raising `--vfs-read-chunk-size` well above that (e.g. `256M`) lets most books get fully cached in a **single** request, effectively eliminating mid-read loading.
* Smaller files still only pull as many bytes as they actually contain (chunk size is a ceiling, not a fixed download), so there's no bandwidth waste.
* `--vfs-read-chunk-size-limit` and `--vfs-cache-max-size` are separate settings and don't need to change — this issue comes from the *starting* chunk size being too small, not from the doubling ceiling or total cache size.

### ③ How to apply
Changing the mount option requires **restarting the rclone mount process** (this is a system-level rclone setting, not a BookOasis config). If you manage the mount yourself, adjust `--vfs-read-chunk-size` in the launch command or systemd unit and restart the mount. A restart can affect file handles that are open at that moment, so apply it during low-traffic hours.

> [!NOTE]
> The Google Drive API does not support multi-range requests (`Range: bytes=A-B,C-D` in a single request) — it explicitly rejects them with `501 Not Implemented` (verified empirically). So raising the chunk size is the only way to reduce the number of chunk requests per book.

---

## 10. Listen (in-browser TTS)

Reads TXT/EPUB books aloud. Open it with **Listen** in the book menu or **Listen** in the reader menu (Navigate tab). Speech is **synthesized in each user's browser**, so it uses no server CPU.

### ① Requirements
* **HTTPS is required.** Over plain HTTP, WebGPU, multithreading and the model cache are all disabled and speech is slower than real time (the page shows a warning).
* The voice model (Phonon about 75MB by default, about 400MB if you pick Supertonic 3) is downloaded **once per device** and kept in the browser (see ⑤ for the engine).
* Phonon runs on the CPU (WASM) on every device. Supertonic 3 is fastest in browsers with WebGPU (recent Chrome/Edge, Samsung Internet, ...) and otherwise falls back to WASM.
* **iPhone/iPad** always synthesize with WASM so playback continues with the screen off, starting at "Normal" quality.
  * **A17 Pro or newer** is recommended (iPhone 15 Pro and later, iPad mini 7, ...). **iPhone 14 and older** cannot keep up with playback and stutter often, so they are not recommended.

### ② Server side (usually nothing to do)
* By default the browser downloads the model straight from Hugging Face.
* If the Hugging Face CDN blocks the browser request (CORS), the server downloads the model once into `cache/tts_models/<revision>/` and serves it instead. This needs about 400MB of disk and outbound internet access. In Docker it lives in the `./cache` volume, so it survives container rebuilds.
* This download is **not affected by the admin external-domain whitelist** (the URL is fixed in code, so there is nothing to register).
* However, if a **firewall or proxy blocks outbound traffic from the server**, loading the model fails. Allow HTTPS (443) to: `huggingface.co`, `*.hf.co` (e.g. `us.aws.cdn.hf.co`), `*.xethub.hf.co`. Downloads start at `huggingface.co` and are redirected to the CDN.

### ③ Behaviour notes
* The voice engine tends to drop characters when given a very short sentence on its own, so short sentences are read together with their neighbours.
* EPUB items that contain only images (covers, illustrations) or a single title line are skipped.
* Standalone hanja are read with Korean readings (e.g. 運命 → 운명, 女人 → 여인). The table comes from Unicode Unihan data (`static/lib/hanja/`, Unicode License V3); characters with several readings and personal names may occasionally be read differently.
* Listening also updates reading progress (same units as the reader: 4,000-character pages for TXT, chapters for EPUB). Listening to the end marks the book as completed.

### ④ Server pre-generation (optional, off by default)
Synthesizing on the device drains the battery, and slower devices (iPhone 14 and older, ...) cannot keep up with playback. With server pre-generation, **the server prepares books users pick in advance** and the device only downloads and plays them.

> **How it is meant to be used**: listen to a book you want right now with "Listen" as usual, and **pre-generate the books you will listen to tomorrow the day before.** Large books can take hours (e.g. about 11 hours for an 18-volume set). Generation starts from where you left off, so the part you will continue from is ready soon, even before the whole book is done.

* **Enable**: Settings → General → **Listen server pre-generation** → "Enabled". The same card shows whether the server is ready (availability, queued/running jobs, cache size).
* **Server requirements**: the Python packages `numpy` and `onnxruntime` (included in the Docker image) and `ffmpeg`. For native installs run `pip install numpy onnxruntime` and restart. The server downloads the same voice model files as the browser once, into `cache/tts_models/`.
* **Use**: **Pre-generate audio** in the book menu, or **Pre-generate** in the Listen settings sheet. It uses the requester's listening settings (voice, speed, quality) and generates **from the last read or listened position first** (then the rest from the start). While it runs, the Listen screen picks up newly generated sentences and plays them from the server. When listening with the same settings the pre-generated audio is used; sentences that differ or are missing are synthesized on the device as before.
* **Notification**: when finished, the Listen screen shows it as pre-generated (with a toast if it is open), and the webhook event `tts.ready` is sent (human notification channels such as Telegram/Discord and the standard event webhook — see [guide_plugins_en.md](guide_plugins_en.md)).
* **Server load**: one book at a time, using the configured number of CPU threads (default 2). Reference (i7-1195G7, 4-core laptop CPU): about 8.5x real time with 2 threads at Normal quality, roughly one hour for a 200,000-character book. Synthesis runs at the **lowest OS priority (nice 19)**, so it yields the CPU to web requests and scans and only runs at full speed when the server is otherwise idle. High CPU usage readings therefore barely affect service responsiveness.
* **Storage**: audio is stored per book under `general/books/<book id>/<voice>_<quality>_<speed>_<audio quality>/` in the **audio storage path** on the same card (absolute path; empty means `<install folder>/tts_audio`), one `chNNNN_00.pack` file per chapter. Above the configured cap (default 10GB, per session) the least recently played **books are removed as a whole**. Changing the path does not move existing audio; it is generated again.
* **Audio quality**: choose Standard (64kbps, default) or Compact (32kbps · 24kHz, half the size) on the same card. Standard is about 29MB per hour, so a 200,000-character book takes 150-200MB and a long novel several GB. Compact slightly blurs sibilants. A change applies to books generated afterwards.
* **See and delete generated audio**: **Ready to Listen** in the sidebar (☰ menu on mobile) lists every book with stored audio, with size and length. Tap 🎧 to listen or 🗑 to delete that book's audio (the original requester and admins only).
* **Upgrading to v2.8.0**: audio made by earlier versions (one file per sentence) uses the old layout and is removed automatically on first start. Generate the books you need again.
* **Docker note**: files outside a volume are lost when the container is recreated, so the feature **only works when the storage path is on a mounted volume**. Current compose files include the `./tts_audio:/app/tts_audio` volume, so leave the path empty. With an older compose file, add that volume or set the path to another mounted location (otherwise the admin card shows "unavailable" with the reason).
* If a restart or deploy interrupts a job, it resumes on the next start and skips sentences that were already generated.

### ⑤ Voice engine: Phonon (default) / Supertonic 3
The default engine is **Gradium Phonon 40M Korean**. It reads novels more naturally, the model is about 75MB, and it generates fast (about 4-7 times real time on the CPU, depending on the device). WebGPU failed on too many devices, so it is not used since 3.3.0.

* **License**: the Phonon weights are **CC BY-NC 4.0 (non-commercial use only)**. If your server is run for profit, set Settings → General → **Listening (TTS)** → **Voice engine** to **Supertonic 3** (commercial use allowed). The Listen settings sheet shows the credit and license. The runtime (`static/lib/phonon-tts`, npm `phonon-tts`) is MIT OR Apache-2.0.
* **Nothing to configure**: the server downloads the model once from a mirror on the BookOasis_stable releases (unchanged originals), checks its sha256, keeps it in `cache/tts_models/phonon-40m-ko/<revision>/` and serves it from the same origin. Each browser downloads it once and keeps it. If a firewall blocks outbound traffic, allow HTTPS (443) to `github.com`, `objects.githubusercontent.com` and `huggingface.co` (voice files).
* **If the mirror is unreachable**: put a read token of a Hugging Face account that accepted the terms of [gradium/phonon-40m-ko](https://huggingface.co/gradium/phonon-40m-ko) in the environment variable `TTS_PHONON_HF_TOKEN`; the server then downloads from the official repository. Only the server uses the token; it is never sent to browsers.
* **Voices and speed**: six voices (female: Yerin, Mijin, Hyesun; male: Hyunwoo, Jinwoo, Kyungmin) and no quality setting. Speed is applied as playback rate, so changing it does not regenerate audio.
* **If it fails**: when the model cannot be downloaded, the Listen screen says so and uses Supertonic 3.
* **Server pre-generation**: while Phonon is the engine, ④ is unavailable (its menu and the "Ready to Listen" list are hidden). Switch the engine to Supertonic 3 if you need pre-generation. Server-side Phonon synthesis is planned for a later version. Audio made earlier is not deleted.

---

## 11. Notifications (🔔) and Problem Cards

The top 🔔 **Notifications** shows scans, voice pre-generation, system warnings and problem cards in one list (formerly "Scan activity").
Design background: [plan_unified_notification_queue.md](plan_unified_notification_queue.md).

Even alerts that need action are never shown as toasts or popups. Reading comes first, so the app only uses marks you click into, like the icon dot and the category warning mark.

### ① List and icon
* **Colors and labels**: errors/action required (red) -> running (amber) -> recent (new blue · done green · cancelled gray).
* **Icon dot**: amber while something runs, red when something needs action (admins only). A category with an open action-required card also gets a **red warning mark** next to the ⓘ on its book-list title (admins only); clicking it opens that card in the notification center. Regular accounts only see their own voice pre-generation, and the icon dims when there is nothing.
* **Recent items**: category scan results (new/failed books) stay for 7 days (up to 50). Automatic scans that changed nothing are hidden; scans you started yourself show "no change" too.
* **[Clear]**: hides recent items from your list and marks notice cards as "Got it". Running and action-required items stay, and [Undo] in the toast restores them. Muting notice cards is shared state, so it applies to other admins too.

### ② Problem cards
The same cause is grouped into one card per **problem kind x category**; expand it to see series, then books. Cards clear themselves when the next scan finds things healthy.

| Card | Meaning | Action |
| :--- | :--- | :--- |
| Remote drive disconnected | The category folder/mount is unreachable. The scanner removes no books meanwhile. Brief blips are ignored; shown only after 10+ minutes | Check the mount, then rescan |
| Possible mass move/delete | 20%+ (and 20+) of the category newly vanished in one scan - moving to the trash is held | Check renamed folders etc. -> rescan or [Move to trash] |
| Missing file · moved to trash | Missing files were moved to the trash (deleted after 7 days) | Rescan if they are back |
| Corrupt file / cover extraction failed | File errors during the scan | Check the original, then rescan |
| Background task failing | An automatic task keeps failing | Clears on the next success |
| User report | A regular user pressed [Notify administrator] at a viewer error | Check with [Diagnose], then [Resolved] |
| `<plugin name> · …` | Raised by a plugin (the plugin name is always shown first) | The button the plugin provides |

* **[Got it]**: hides the card up to its current count; it shows again when more targets are added.
* **7-day trash auto-empty**: 7 days after a book went to the trash it is deleted permanently on the next scan (books whose files are back are restored instead).

### ③ Book [Diagnose]
From the book menu (single volume, general/adult books) or a book row in a problem card, **[Diagnose]** checks DB record -> remote connection -> file exists -> file format and shows the cause with an action (rescan folder / rescan this book).
It only reads, and reports "slow" if the remote drive does not answer within 15 seconds. The MCP tool `diagnose_book` returns the same result.

### ④ User reports
When a book fails to open in the viewer, regular users see **[Notify administrator]** in place (admins see [Diagnose] instead).
Reports gather in a "User report" card; reporting the same book again only increases the count. Users can only report books they can see, up to 30 per hour.

### ⑤ Viewer diagnostic log
Use it to report problems that depend on the device or timing, such as TXT/EPUB text that overlaps or is cut off on one device, or audio/video that stops. Readers see nothing on screen.

1. Settings > General > **Viewer diagnostic log**: pick a duration (1 hour / 24 hours / 7 days) and **[Turn on]**. It applies at once, without [Save]. The MCP tool `set_client_diag` does the same.
2. On the device with the problem, **reopen** the viewer and reproduce it (a viewer opened before turning it on does not log).
3. Send `logs/client_diag.log`. It holds layout values only (window size, zoom, column width, scroll position, font state and so on): no book text, titles or book ids, and no server paths or IPs. Users appear as numbers (`user=`).
4. When done, **[Turn off now]**. It also turns itself off when the time runs out.

* While it is on, every user's viewer logs. The file stays at most 10 MB (5 MB + the previous file `client_diag.log.1`).
* On Docker, `logs/` is inside the container: copy it out with `docker cp bookoasis:/app/logs/client_diag.log .`. Updating (recreating) the container deletes the file, so copy it first.
* On Windows (waitress), rolling over at 5 MB can fail while the file is open. Turn it off, move the file, and turn it on again.

## 12. Table View (metadata cleanup)

In the book list title row, **[Default | By Author | Table]** → **Table** shows one series per row. It is meant for finding series with empty metadata and filling them in place.

* **When it appears**: admin account, a category or "All" of general/adult books, and a wide screen (wider than 900px). Audiobooks, video courses and phone layouts have no button.
* **Sort**: click a header to sort by that column, click again to reverse. Rows with an empty value always go last.
* **Empty values**: shows only series where every selected field is empty (e.g. author + genre). Values come from the representative volume of the series.
* **Columns**: choose which columns to show. The choice is stored in this browser only.
* **Search and genre/tag filters**: the top search box and filter apply to the table too. Table search looks at series name, alias and author only (not volume titles).
* **CSV**: downloads every row matching the current filters, with the visible columns (UTF-8 with BOM so Excel reads it correctly). It is for review only; uploading a CSV back to bulk-edit is not supported.

### ① Editing cells
Click (or press Enter on) an alias, author, publisher, ISBN, genre, tags, rating level or status cell to edit it.

* **Enter** or clicking elsewhere saves, **Esc** cancels, **Tab** saves and moves to the next cell.
* Saving behaves like [Edit info] on the series page: it applies to every volume of the series and **locks** the series so the next scan does not overwrite it.
* The **Description** column shows an icon (bright when a description exists, dimmed when empty). Click it to edit in a small popup that keeps line breaks. Save with **Ctrl+Enter** or [Save], close with **Esc**. Saving locks the series like any other cell.
* The padlock in the Locked column is a toggle: click a closed padlock (locked) to unlock, or a dimmed open padlock (unlocked) to lock. A locked series keeps its metadata when the next scan runs.
* Rows without a series name (loose single volumes) cannot be edited here.
* An edit applies only to the series in that category. A series with the same name in another category is not changed.

### ② Fixing many series at once: kavita.yaml
Fix a few series in the cells; for many, **put a `kavita.yaml` in each series folder and scan**. The values live in the file, so they come back after a reinstall or database move. The next scan picks up a yaml added to a folder that was already scanned.

* **A locked series ignores kavita.yaml.** Editing any cell locks the series, so unlock it first if you want the yaml to apply, then scan.
* For the file format, see `kavita_yaml.py` in [guide_scanner_parser.md](guide_scanner_parser.md).

The MCP tool `list_series_table` returns the same table.

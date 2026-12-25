# 🧩 Plugin Development Guide (New Standard)

This document describes the current plugin standard for BookOasis metadata/dashboard plugins.

> Scope: external provider plugins under `plugins/metadata/`.
> For scanner parser modules, use [guide_scanner_parser.md](./guide_scanner_parser.md).

---

## 1. Core Principle

- The core must not know plugin-specific names, routes, or internal helper methods.
- The core only relies on shared contracts.
- Plugin extension should be completed inside `plugins/metadata/` without core code forks.

### License and Documentation Principle

- BookOasis core is licensed under [AGPLv3](../LICENSE). Paid or closed-source plugin distribution is not supported — the current plugin architecture (subclassing a core base class and running in-process with the core) sits directly at odds with the openness AGPL requires, and more fundamentally, it goes against BookOasis's development philosophy. Plugins are expected to be open source, same as the core.
- **"An undocumented feature is a dead feature"** — this is BookOasis's development philosophy, and plugins are no exception. We strongly recommend every plugin ship its own `README.md` and any guide docs it needs inside its own folder. A feature with no documentation is invisible to other developers, and eventually to your own future self — which makes it effectively nonexistent.

### Compatibility Matrix (Core ↔ Plugin Contract)

| Core Version Range | Required Contract | Optional Contract | Notes |
| :--- | :--- | :--- | :--- |
| 1.0.0 ~ 1.0.4 | `search`, `apply` | `dashboard_widget`, `get_dashboard_data` | Both folder-based and single-file plugins supported |
| 1.0.5 ~ 1.0.6 | `search`, `apply` | `get_context_menu_items`, `run_context_menu_action`, `update_manifest` | Context menu and sample update support |
| 1.0.7 | `search`, `apply` | `on_scan_new_books_detected`, `dispatch_webhook`, `update_manifest` | Standard event webhooks (`book.new/read/finish`) recommended |
| 1.0.8 | `search`, `apply` | `detail_sidebar_widget`, `get_detail_sidebar_data` | Added book detail page sidebar widget contract ("More by this author", etc.) |
| 1.0.9 | `search`, `apply` | `home_widget` | Added the actual home-dashboard widget contract, shown only when a user turns on "home dashboard plugin layout mode" (§5-1) |
| 1.1.0 | `search`, `apply` | `detail_view` | Added a contract for replacing the entire book detail page body with a custom screen (single slot per session) |
| 1.1.1 | `search`, `apply` | `dashboard.html`/`dashboard.css`/`dashboard.js` | `home_widget` can now use full custom CSS/images - rendered in a per-widget Shadow DOM for isolation (§5-1) |
| 1.1.2 (BookOasis 2.8.4+) | `search`, `apply` | `report_problem`, `resolve_problem` | Raise/resolve problem cards in the admin notifications - base-class helpers, additive contract (see "Admin Notification Problem Cards") |
| 1.1.3 (BookOasis 2.8.4+) | `search`, `apply` | `lookup_music_album` | Look up album info for music-category albums without album.yaml - additive contract the core calls in the background (see "Music Album Lookup") |
| 1.1.4 (BookOasis 2.9.4+) | `search`, `apply` | `home_widget.frame` | `'none'` shows a home widget without its title bar - for banner-style widgets, additive field (§5-1 "Frame") |
| 1.1.5+ (current, BookOasis 3.0.0+) | `search`, `apply` | CSS `--app-fs-*` / `--app-fw-*` / `--app-lh-*` / `--app-space-*` | Type and spacing step CSS tokens - additive variables (see "Type & Spacing Tokens" in guide_plugins.md) |

Compatibility rules:

- Core guarantees only the **required contract**.
- Optional hooks may be unavailable in older cores; implement plugin-side feature detection/fallbacks.

### Plugin ID Naming Convention (Collision Avoidance Philosophy)

The BookOasis plugin ecosystem aims to be **fully autonomous, with no central approval or issuing authority**. We deliberately do not adopt a Jellyfin-style model where the server issues a GUID — developers should be able to build and distribute plugins freely, with no registration process required.

That said, two developers can independently pick the same `id`, causing a real collision (overlapping settings keys, routes, or DB storage locations). To avoid this, plugins should self-declare a **namespace prefix using a string they can already prove ownership of**, without any central registry.

- Recommended format: `<developer namespace>.<plugin name>` (e.g. `leeyj.spotify_mood` — a GitHub handle or personal domain works well, since it's naturally unique to that developer already).
- This uses the same trust model as npm/pip package naming — no central authority issues or verifies the prefix; developers just pick something they can already show is theirs.
- The user-facing `name` (display name) may duplicate freely. Only `id` is used for actual identity/collision avoidance.
- Collision detection happens **locally, at install time** — if a plugin with the same `id` already exists, installation is blocked with a warning. No server centrally approves or rejects `id` values.

---

## 2. Directory Structure

Folder-based layout is recommended.

```text
plugins/metadata/
  my_plugin/
    __init__.py
    my_plugin.py
    VERSION            # Required: version file for auto-update
    index.html         # Category Full-Page View UI template
    style.css          # Category Full-Page View CSS
    script.js          # Category Full-Page View JS
    settings.html      # Optional: Custom Settings Form UI (defaults to config_schema)
    settings.css       # Optional: Custom Settings Form CSS
    settings.js        # Optional: Custom Settings Form JS
    requirements.txt   # Optional: 3rd-party python dependencies
```

### 🔒 Security & Directory Constraints (Strict Protections)

BookOasis media server enforces strict **runtime security constraints**:

1. **Path Traversal Protection (`../` Blocked)**:
   - When serving UI templates or static assets, any attempt to break out of the directory using `../` or `..\` is detected and blocked by `MetadataFactory`, raising a `SecurityError`.
   - Template resources are strictly isolated within `plugins/metadata/{plugin_id}/`.
2. **Symlink Restrictions**:
   - Symlinks pointing to paths outside the plugin directory (such as `/etc/passwd` or system files) are forbidden and rejected.
3. **Package & Core Protection**:
   - Packages specified in `requirements.txt` are installed into an isolated `libs/` subfolder. Attempts to overwrite core framework packages (`Flask`, `pypdfium2`, `Pillow`, etc.) are automatically blocked.
4. **Unrestricted HTML5 Tags & XSS Mitigation Rules**:
   - Full HTML5 tags (`<canvas>`, `<svg>`, `<table>`, `<form>`, `<input>`, `<button>`) and custom CSS/JS are allowed in `index.html`.
   - Developers must sanitize external 3rd-party API responses before rendering to prevent XSS.
5. **Process-Spawn Protection (default)**:
   - By default, if plugin Python code calls `import subprocess`, `os.system()`, `os.popen()`, or any `os.exec*`/`os.spawn*` variant, `MetadataFactory` catches it in a static scan before loading and refuses to load (raising `SecurityError`).
   - This check applies only to the plugin author's own code under `plugins/metadata/{plugin_id}/`, not to third-party packages installed into `libs/` via `requirements.txt`, nor to BookOasis core (ffmpeg/rclone, etc.).
   - The static scan only catches honestly-written forms like `import subprocess`; it is not a sandbox and cannot catch code that deliberately tries to evade detection (e.g. `getattr(os, 'sy'+'stem')`).
   - A plugin that genuinely needs to spawn a process can only load if the server admin explicitly sets `ALLOW_PLUGIN_SUBPROCESS=true` in `.env`. Even then, which plugin used which call is logged only to `logs/plugin_subprocess_allowed.log` and never surfaced in the dashboard — an opt-in the admin makes deliberately, for plugins they trust.

### 🎨 Dual-UI Serving Architecture

BookOasis plugins support dual UI bundles tailored to specific views:

1. **Category-Level Full-Page View UI (`index.html`, `style.css`, `script.js`)**:
   - Rendered in full-page viewport when clicking the plugin's category item in the left sidebar.
2. **Admin Settings Form UI (`settings.html`, `settings.css`, `settings.js`)**:
   - Rendered inside the plugin configuration card under **[Settings ⚙️] -> [Plugin Settings]**.
   - If `settings.html` is omitted, BookOasis automatically generates standard form inputs from the plugin's `config_schema` array.

---

## 3. Provider Contract

All providers must inherit `BaseMetadataProvider`. Keep importing it as `from plugins.metadata.base import BaseMetadataProvider`; the code itself lives in [plugin_framework/metadata_base.py](../plugin_framework/metadata_base.py) and updates with the image regardless of the bind-mounted `plugins/` folder.

Recommended class attributes:

- `id` (str): plugin identifier — see §1 "Plugin ID Naming Convention" for the namespace-prefix rule
- `name` (str): display name
- `is_searchable` (bool): show in manual metadata search modal
- `config_schema` (list): settings form schema (used for auto-generated form)
- `dashboard_widget` (dict or None): widget metadata for the **[Plugins] common desk tab** or an exclusive tab — not the actual home screen, see §5
- `home_widget` (dict or None): widget manifest shown on the **actual home dashboard**, but only when the user has turned on "home dashboard plugin layout mode" (see §5-1). Easy to confuse with `dashboard_widget` — they are separate contracts and a plugin may declare both.
- `category_tab` (dict or None): category-level plugin manifest (`title`, `icon`, `order`, `sessions`)
- `detail_sidebar_widget` (dict or None): book detail page sidebar widget manifest (`title`, `order`, `sessions`)
- `smart_recommend_widget` (dict or None): manifest for a widget on the "Smart Recommend" screen (recent-series-based recommendations) — same idea as `detail_sidebar_widget`, different screen. Implement `get_smart_recommend_data(self, db_type, context)` (context only carries `series_name`/`library_id`); the item schema is identical to `get_detail_sidebar_data()`.
- `detail_view` (dict or None): manifest for replacing the entire book detail page body with a custom screen (`title`, `sessions`) - see "Replacing the Entire Book Detail Page Body" below
- `update_manifest` (dict or None): plugin-owned update declaration contract
- `admin_only` (bool, default `False`): when `True`, every contract this plugin declares (dashboard widget, home widget, category tab, sidebar/smart-recommend widgets, book/annotation context menu items — everything) is completely hidden from any session whose role isn't `admin`. Use this for plugins that do something dangerous, like executing shell commands. This is a fail-closed rule that cannot be overridden per-user via the `PERM_CATEGORY_` permission matrix in Settings → Permissions — it takes priority over that matrix, and new accounts stay blocked by default.

### Category-Level Plugins Specification
To promote a plugin beyond a dashboard widget into a **First-Class Citizen Category Menu in the Left Sidebar** with full-page custom UI:

```python
class MyCategoryPlugin(BaseMetadataProvider):
    id = "my_category_plugin"
    name = "My Custom Library"
    is_searchable = False

    category_tab = {
        "title": "My Custom Library",
        "icon": "fa-solid fa-chart-line",
        "order": 80,
        "sessions": "all"  # optional, see "Scoping to sessions" below
    }
```

#### Scoping to sessions (`sessions`)
`category_tab.sessions` declares which session(s) — general/adult/audiobook/video — this plugin's sidebar tab appears under.

- Omitted: defaults to `general` only (backward-compatible with plugins written before this field existed).
- `"all"`: appears in all 4 sessions.
- A list like `["adult"]` restricts it to specific sessions — e.g. an adult-content plugin declaring `sessions: ["adult"]` will never appear under the general-books sidebar, only under the adult session.
- Per-account visibility (on/off per user) is still managed separately, from the 'General' tab of the admin permission matrix. `sessions` controls *which session it can appear in*; the permission matrix controls *which users see it*.

#### UI Template Tag Specification (Full HTML5 Support)
Category-level plugin UI templates (`index.html`, `style.css`, `script.js`) enjoy **100% unrestricted HTML5 tags (`<canvas>`, `<svg>`, `<table>`, `<form>`, `<input>`, `<button>`) and custom CSS/JS execution**.

Required methods:

- `search(self, db_type, query)`
- `apply(self, db_type, book_id, item_data)`

Dashboard method (for widget plugins):

- `get_dashboard_data(self, db_type, limit=10)`

Return shape:

- Success: `{'success': True, 'items': [...]}`
- Failure: `{'success': False, 'error': '...'}`

### Book Detail Page Sidebar Widgets

To mount a widget in the book detail page's right sidebar (formerly the core-hardcoded "More by
this author" section), declare `detail_sidebar_widget`. If multiple plugins declare it, their
sections simply stack in `order` - unlike category-level plugins, this is not a single slot that
plugins compete for.

```python
class MyDetailSidebarPlugin(BaseMetadataProvider):
    id = "my_detail_widget"
    name = "Music for this book"
    is_searchable = False

    detail_sidebar_widget = {
        "title": "Music for this book",
        "order": 60,
        "sessions": "all"  # same rule as category_tab - defaults to general only if omitted
    }

    def get_detail_sidebar_data(self, db_type, context):
        # context: series_name, library_id, book_id, author, genre, tags
        return {
            "success": True,
            "items": [
                {"item_type": "metric", "metric": "Suggested mood", "value": "Mellow jazz"},
            ],
        }
```

`get_detail_sidebar_data(self, db_type, context)` returns the exact same `items` schema as the
dashboard widget's `get_dashboard_data` - no new schema to learn:

- `item_type: "metric"` + `metric`/`value`/`description`: a free-form card unrelated to any book. Creative widgets that never touch a core book id (e.g. "play music matching this book") are fully supported this way.
- an item with `link` (external URL): renders as a simple card that opens in a new tab. The core does not validate the URL's existence, so it can point anywhere.
- `book_id`/`series_name` (optionally `library_id`, `file_format`, `cover`, `title`): a card linked to a core book. Clicking opens the detail page, and a "Resume" button appears when `file_format` is present. A non-existent `book_id` just fails open gracefully like a dead link, so no pre-validation is required.
- Including `title` in the response overrides the manifest's default section title dynamically (e.g. switching to "Similar tags" based on the book's genre).

Reference implementation: [sample_plugins/metadata/author_other_books](../sample_plugins/metadata/author_other_books/author_other_books.py) - a straight port of the old core-hardcoded "More by this author" feature. Admins can copy this folder into `plugins/metadata/` to enable it, and plugin authors can use it as a starting point for other algorithms (related books, similar tags, etc.).

**Performance note**: `get_detail_sidebar_data()` is called every time a book detail page opens. Re-running an expensive aggregate query over the whole books table on every call makes the widget noticeably slow to appear - as the `author_other_books` sample does, strongly consider caching the result for a TTL via `self.cache_get()`/`self.cache_set()` (the plugin's dedicated Redis cache).

### Smart Recommend Widgets

The "Smart Recommend" screen (sidebar menu; per recently-read-series tab, core computes
recommendations from genre/tags/author overlap) can be extended the same way as the detail
sidebar. Declare `smart_recommend_widget` and implement `get_smart_recommend_data(self, db_type,
context)` - `context` only carries `series_name`/`library_id` (less than the detail sidebar gets).
Return shape and item schema (`book_id`/`link`/`item_type: "metric"`) are identical to
`get_detail_sidebar_data()`.

```python
class MySmartRecommendPlugin(BaseMetadataProvider):
    id = "my_smart_recommend"
    name = "Custom Recommendations"
    is_searchable = False

    smart_recommend_widget = {
        "title": "Custom Recommendations",
        "order": 10,  # lower than the core sections (genre/tags/author) places it above them
        "sessions": "all",
    }

    def get_smart_recommend_data(self, db_type, context):
        series_name = context.get("series_name")
        library_id = context.get("library_id")
        return {"success": True, "items": [...]}
```

When multiple plugins declare `smart_recommend_widget`, their sections stack by `order`; the core's
own genre/tags/author sections always render after all plugin sections.

Reference implementation: [sample_plugins/metadata/series_official_relations](../sample_plugins/metadata/series_official_relations/) -
matches a community-shared series-relations DB (sequel/prequel/spin-off, etc.) and populates both
`detail_sidebar_widget` and `smart_recommend_widget` from it. Worth studying for two patterns: a
plugin creating and owning its own table via
`self.get_db_gateway(db_type).execute("CREATE TABLE IF NOT EXISTS ...")` (core schema files never
know about it), and a settings-page "Sync now" button that triggers a background sync by reusing
the generic book-context-menu RPC endpoint (`run_context_menu_action`) instead of adding a new core
route.

### Replacing the Entire Book Detail Page Body (Detail View)

Unlike `detail_sidebar_widget`, which only occupies one section of the sidebar, `detail_view` lets
a plugin completely replace the book detail page's **body** (cover/title/synopsis/volume list).
Like `category_tab`, this is a "single slot" contract: for each session (general/adult/audiobook/
video), the admin picks at most one active plugin from **Settings > Plugin Management > Book
Detail Page Renderer**. The default is always the built-in core screen, and the sidebar widgets
(`detail_sidebar_widget`) keep working regardless of which renderer is selected (separate slot).

```python
class MyDetailViewPlugin(BaseMetadataProvider):
    id = "my_detail_view"
    name = "AniList-style Detail"
    is_searchable = False

    detail_view = {
        "title": "AniList-style Detail",
        "sessions": "all"  # same rule as category_tab - defaults to general only if omitted
    }
```

Place `detail/index.html`, `detail/style.css`, `detail/script.js` in the plugin's directory and
they are served the same way as `category_tab`'s `index.html`/`style.css`/`script.js` (100%
unrestricted HTML5/CSS/JS). `detail/script.js` runs with this signature:

```javascript
// detail/script.js
// pluginId: this plugin's id
// container: the detail page body element (#detail-page-main-content), already populated with
//            detail/index.html's markup
// context: { meta, books, seriesName, libraryId } - meta/books share the same shape as the
//          existing /api/media/detail response (volume list, covers, synopsis, etc.)
function render(pluginId, container, context) {
    const { meta, books } = context;
    container.querySelector('.my-title').textContent = meta.series_name;
    // render the volume list in whatever layout you want with books.forEach(...)
}
render(pluginId, container, context);
```

The bundle is served from `GET /api/media/plugins/<plugin_id>/detail-ui`, which returns 404 for
plugins that don't declare `detail_view` or are disabled.

### Opening Listen (`window.openListen`)

Plugins that render their own volume list (e.g. `detail_view`) can add the same "Listen" button as the core.
It is a global function in the same style as `window.openReader` (no server API call needed).

```javascript
// Only TXT/EPUB can be read aloud (speech is synthesized in the browser from text)
if (window.canListen && window.canListen(book.file_format)) {
    btn.addEventListener('click', function (e) {
        e.stopPropagation();                 // don't also trigger the card click (open reader)
        window.openListen(book.id);          // optional 2nd arg dbType; defaults to the current session
    });
}
```

- Opens in a new tab and tries to start playback right away (if the browser blocks autoplay, a "Tap to listen" overlay appears).
- Reading/listening position sync, progress updates and refreshing the original tab on close are handled by the core.
- Where the global function is not available (iframes, external links), open the URL instead:
  `/listen?book_id=<id>&db_type=<general|adult>&autoplay=1` (also usable as `open_url` from a context-menu action).

### Plugin-Owned Update Contract (`update_manifest`)

Update button visibility and execution rules are not core hardcoding anymore. They are driven by each plugin's own `update_manifest` declaration.

Example (same pattern as `stats_dashboard`):

```python
update_manifest = {
    "enabled": True,
    "provider": "github-raw",
    "raw_base_url": "https://raw.githubusercontent.com/<org>/<repo>/<branch>/plugins/metadata/<plugin_id>",
    "files": ["<plugin_module>.py", "__init__.py", "VERSION"],
    "version_file": "VERSION",
    "version_key": "plugin version",
    "show_sample_update_button": True,
}
```

Field notes:

- `enabled`: whether update support is enabled
- `provider`: currently only `github-raw` is supported
- `raw_base_url`: source path for plugin files
- `files`: files to replace during update
- `version_file`: version source file
- `version_key`: JSON key for version parsing (recommended: `plugin version`)
- `show_sample_update_button`: whether to show sample update button in settings

Execution policy:

- Update is allowed only when `current version < GitHub version`
- 404 on `raw_base_url/files` is expected before push; retry after publishing files

---

## 4. Settings Schema & UI Assets

Plugin config values are serialized into JSON and stored in:

- `settings.key = PLUGIN_CONFIG_{id}`

Supported field types:

- `text`, `password`, `number`
- `checkbox`
- `select` (requires `options`)

Example:

```python
config_schema = [
    {"key": "API_KEY", "label": "API Key", "type": "password", "required": True},
    {"key": "ENABLE_PROXY", "label": "Enable Proxy", "type": "checkbox", "default": False},
    {"key": "REGION", "label": "Region", "type": "select", "options": [
        {"value": "kr", "label": "Korea"},
        {"value": "us", "label": "United States"}
    ]}
]
```

Optional custom settings UI files:

- `index.html`
- `style.css`
- `script.js`

If present, they are automatically loaded in Settings > Plugin Settings.

---

## 5. Dashboard Widget & Exclusive Tab Contract

To render a card inside the dedicated **[Plugins]** category screen, or to display it as an exclusive full-screen tab, define `dashboard_widget` and implement `get_dashboard_data()`.

Example:

```python
dashboard_widget = {
    'title': 'New Releases',
    'subtitle': 'External provider feed',
    'provider': 'Example API',
    'icon': 'fa-solid fa-book-open',
    'limit': 10,
    'all_desk_tab': True,  # (Optional) If True, rendered as an exclusive full-width tab instead of a card (Default: False)
    'supported_types': ['general'],  # (Optional) Allowed library types (e.g. ['general', 'adult']). Omit to display on both.
}

def get_dashboard_data(self, db_type, limit=10):
    return {'success': True, 'items': []}
```

### Layout & Sorting (Sortable.js)
- Widgets with `'all_desk_tab': False` (or omitted) are grouped under the **[Common Desk]** tab in a responsive card grid.
- Users can drag and drop these widget cards to arrange their layouts. The custom order is preserved in the browser's `localStorage`.

Recommendation:

- Keep `get_dashboard_data()` as the only public dashboard entrypoint.
- Keep provider-specific fetch logic in private helpers (e.g. `_fetch_items`).

---

## 5-1. Home Dashboard Widget Contract (`home_widget`)

`dashboard_widget` only places a card in the dedicated **[Plugins] common desk tab** (a separate
sidebar menu). To show a widget on the **actual home screen** users land on first (the one with
reading insights, recently read, and newly added), declare a separate `home_widget`.

Crucially, `home_widget` is only shown **when a user turns on "My Settings > Home Dashboard Plugin
Layout Mode"**. Users who leave that off (the default) keep seeing the existing fixed layout, and
a plugin declaring `home_widget` has zero effect on them — installing a plugin never forces a
change onto users who aren't using it.

Even for users who did turn plugin layout mode on, `home_widget` still doesn't appear
automatically. As more plugins get installed, auto-showing every one of them would clutter the
home screen with widgets nobody asked for — so a widget only joins the layout once the user picks
it from the "+ Add widget" picker at the bottom of the home screen (removing it works the same
way, via the × button on the card). In other words, for plugin authors: installing a plugin means
"it shows up in the catalog," not "it shows up on the home screen."

```python
home_widget = {
    'title': "Today's Pick",
    'subtitle': 'Karaoke Plugin',
    'icon': 'fa-solid fa-music',
    'order': 60,       # the 3 core sections use 10/20/30 - a larger value places you after them by default
    'limit': 10,
    'sessions': 'all',  # same rule as _resolve_plugin_sessions() (all / a list / omitted → general)
    'layout': 'grid',  # 'full' (default) | 'grid' - see below
    'size': 2,  # only matters for 'grid'. 1 (default) / 2 / 3 - see below
}

def get_dashboard_data(self, db_type, limit=10):
    # reuses the same method as dashboard_widget - no new method required
    return {'success': True, 'items': []}
```

### Custom CSS/images (`dashboard.html` / `dashboard.css` / `dashboard.js`)

The `items` returned by `get_dashboard_data()` are rendered by default through a safe whitelist
renderer (`sanitizePluginHtml()`) that only allows text and a handful of inline tags — not enough
to style a widget nicely or add images. If you need full CSS or images, place `dashboard.html`
(optionally `dashboard.css`, `dashboard.js`) in your plugin directory — the same serving mechanism
as category_tab's `index.html`/`style.css`/`script.js`.

```
sample_plugins/metadata/<plugin_id>/
  dashboard.html   # widget markup
  dashboard.css    # widget-scoped styles (full CSS, image backgrounds, etc. all allowed)
  dashboard.js     # (optional) executed as function(pluginId, shadowRoot, items) { ... }
```

The frontend mounts a **Shadow DOM** per widget and renders this markup/CSS only inside it:

- This widget's CSS never leaks into other widgets or the app's global stylesheet (`style.css`, etc.).
- Conversely, the app's global CSS never leaks in either — you must style everything from scratch.
- If `dashboard.js` is present, it runs as `new Function('pluginId', 'shadowRoot', 'items', <dashboard.js content>)`,
  so it can only touch DOM inside the shadow root (same pattern as category_tab's `script.js`
  receiving `container`, except it receives the shadow root instead, for isolation).

**Caution:** the `dashboard.html`/`dashboard.js` code itself is fully trusted, exactly like a
category_tab view (it's plugin code an admin chose to install). However, escaping any dynamic
value returned by `get_dashboard_data()` (external API text, file names, etc.) before interpolating
it into this markup is the plugin's own responsibility — Shadow DOM isolates style/DOM, it does not
protect against an XSS bug the plugin itself introduces.

If these files are absent, the existing `items` + whitelist-renderer path works unchanged (fully
backward compatible — existing plugins need no changes).

### Layout (`layout`)

The home screen is a CSS Grid container, so each widget declares whether it takes a full row or
sits as a card alongside other widgets in the same row.

- `'full'` (default when omitted): same treatment as the 3 core sections — spans the entire
  width as its own row.
- `'grid'`: placed as a card into the `minmax(320px, 1fr)` grid alongside other `layout: 'grid'`
  widgets, so several can sit side by side when there's room. `size` picks how many cells to
  span: `1` (default), `2`, or `3` - the grid wraps to the next row on its own when the screen is
  too narrow for that many columns.

### Frame (`frame`, BookOasis 2.9.4+)

By default (`'card'`, when omitted) the core wraps the widget in a card with a title bar (icon, title,
provider, remove ×). With `'none'` there is no title bar, card padding or border - the `dashboard.html`
content is the widget itself, for banner-style widgets where the picture is the whole point. The remove
(×) button appears over the top-right corner on hover. Example: `sample_plugins/metadata/home_banner/`.

Users with plugin layout mode on can drag-reorder core widgets (reading insights/recently
read/newly added) together with `home_widget` plugin cards right on the home screen; the order is
saved server-side (not `localStorage`) so it stays consistent across devices. See
[docs/plan_home_dashboard_pluginization.md](./plan_home_dashboard_pluginization.md) for the full
design background.

### Recommendation: keep `get_dashboard_data()` fast, and cache it if it isn't

The home screen's layout (card order/width) is now decided server-side at page render time, so it
never reflows on you anymore. But each card's **content** still only appears once
`get_dashboard_data()` resolves after the card shell is already shown - a slow plugin only keeps
its own card spinning (widgets fetch independently and in parallel, so it never blocks other
widgets or the core sections).

- If your plugin calls an external API, cache the result with `self.cache_get()`/`self.cache_set()`
  (Redis-backed, TTL configurable) so you're not re-hitting that API on every home screen load.
- If a DB query is heavy (e.g. a full table scan), cache it and make sure it's actually indexed
  (see `sample_plugins/metadata/stats_dashboard` for a reasonable example).
- Never do an uncached, multi-second synchronous network call inside `get_dashboard_data()` - this
  path runs every time a user opens the home screen, including on every session-type switch.

---

## 6. Book Context Menu Extension Contract

You can dynamically expose plugin items in the shared book context menu (dashboard/list/detail views).

Optional provider methods:

- `get_context_menu_items(self, db_type, context)`
- `run_context_menu_action(self, db_type, action_id, context)`

`get_context_menu_items()` example:

```python
def get_context_menu_items(self, db_type, context):
    return [
        {
            'id': 'open_vendor_search',
            'label': 'Search Title on Vendor Site',
            'icon': 'fa-solid fa-up-right-from-square',
        }
    ]
```

`run_context_menu_action()` return shape:

- Success: `{'success': True, 'message': '...', 'open_url': 'https://...'}`
- Failure: `{'success': False, 'error': '...'}`

Frontend rendering notes:

- Context menu items are automatically grouped by `plugin_name` with section headers/separators.
- If a plugin returns multiple actions, they are shown under the same plugin section.

Default `context` fields:

- `book_id`
- `book_title`
- `is_volume_detail`
- `library_id`

Core boundary:

- Core only handles shared endpoints/schema.
- Real menu definitions and behaviors stay inside plugins.

`stats_dashboard` context menu example:

- Item: `Show Reading Stats Summary`
- Action: reads current library stats and returns a toast message payload

### Sample: Naver Book Search Context Menu

A simple and useful starter plugin is one that opens an external search page from the current book title. It does not need an API key and works entirely through the context menu contract.

Sample file:

- [sample_plugins/metadata/naver_book/naver_book.py](../sample_plugins/metadata/naver_book/naver_book.py)

Core behavior:

- Read `book_id` and `book_title` from the context payload.
- Optionally re-fetch the latest `title` and `author` from `books` using `self.get_db_gateway(db_type)`.
- Return `open_url` from `run_context_menu_action()` to open Naver Book search in a new tab.

Example return payload:

```python
{
    'success': True,
    'message': 'Naver Book search page opens in a new tab.',
    'open_url': 'https://book.naver.com/search/search.naver?query=...'
}
```

## 7. Annotation (Highlight) Context Menu Extension Contract

Text selected in the EPUB/TXT reader can be saved as a highlight, and right-clicking (PC) or
long-pressing (mobile) a highlight opens a context menu that follows the exact same extension
pattern as the book context menu. The core only handles storing/anchoring/rendering highlights —
what to *do* with a highlight (export to Obsidian/Notion, sync to an external notes app, etc.) is
entirely up to plugins.

Optional provider methods:

- `get_annotation_context_menu_items(self, db_type, context)`
- `run_annotation_context_menu_action(self, db_type, action_id, context)`

Return shape is identical to the book context menu (see `get_context_menu_items`/`run_context_menu_action` above).

`context` fields:

- `annotation_id`
- `book_id`
- `book_title` — **always overwritten server-side with the current DB value**; the client-sent
  value is only a fallback used if the lookup fails, so don't rely on it being authoritative
- `series_name` — `null` for standalone (non-series) books
- `cover_image` — cover image URL normalized to an app-relative path (`/covers/...`), or `null` if none
- `format` (`epub` or `txt`)
- `chapter_idx` (`null` for TXT)
- `quote` — the highlighted source text
- `note` — user-entered note (`null` if none)
- `color`

> Core resolves `book_title`/`series_name`/`cover_image` itself by looking up `book_id` in the
> `books` table on every request — plugins don't need to re-query via
> `self.get_db_gateway(db_type)`. Because this project's file-naming convention usually already
> embeds the volume/episode number in the title (e.g. `05권`, `Chapter 1 ...`), `book_title` +
> `series_name` together are enough to identify which volume/episode a highlight came from without
> a separate numeric field.

Example:

```python
def get_annotation_context_menu_items(self, db_type, context):
    return [
        {
            'id': 'export_to_obsidian',
            'label': 'Export to Obsidian',
            'icon': 'fa-solid fa-file-export',
        }
    ]

def run_annotation_context_menu_action(self, db_type, action_id, context):
    if action_id != 'export_to_obsidian':
        return {'success': False, 'error': 'unknown action'}

    quote = context.get('quote', '')
    book_title = context.get('book_title', '')
    series_name = context.get('series_name') or book_title
    cover_image = context.get('cover_image')  # attach to note frontmatter if desired
    note_body = f"> {quote}\n\nSource: {series_name} — {book_title}"
    # e.g. use Obsidian's Advanced URI plugin obsidian:// scheme to create a new note
    obsidian_url = f"obsidian://new?vault=MyVault&content={note_body}"
    return {'success': True, 'message': 'Sent to Obsidian.', 'open_url': obsidian_url}
```

### Actions That Need User Input (`prompt` Response)

Some actions — like "let the user type their own note/annotation" — need text input before they can
run. `run_annotation_context_menu_action()` executes headlessly on the server so it cannot show an
input UI directly. Instead, return **a request asking the frontend to show one**; the frontend
displays a modal, collects the value, and **calls the same `action_id` again** — this time with
`context['prompt_value']` set to what the user typed. Check for the presence of `prompt_value` to
tell the "first call" apart from the "re-call with user input".

`prompt` request shape:

```python
{
    'success': True,
    'prompt': {
        'title': 'Add Note',
        'message': 'Write a note for this highlight.',  # optional
        'placeholder': 'Note content...',                # optional
        'default_value': '',                              # optional, pre-fill with an existing value
        'multiline': True,                                # optional, defaults to True (textarea)
        'submit_label': 'Save',                            # optional
    }
}
```

Full example — storing the note in **the plugin's own storage** (a JSONL file, a separate SQLite
database, whatever you like — not core's database):

```python
def get_annotation_context_menu_items(self, db_type, context):
    return [{'id': 'add_note', 'label': 'Add Note', 'icon': 'fa-solid fa-pen'}]

def run_annotation_context_menu_action(self, db_type, action_id, context):
    if action_id != 'add_note':
        return {'success': False, 'error': 'unknown action'}

    if 'prompt_value' not in context:
        # Step 1: no input yet, ask the frontend to show an input dialog
        return {
            'success': True,
            'prompt': {
                'title': 'Add Note',
                'placeholder': 'What do you think about this passage?',
                'default_value': self._load_note(context['annotation_id']) or '',
                'submit_label': 'Save',
            }
        }

    # Step 2: called again with the user's input — do the actual save here
    note_text = context['prompt_value']
    self._save_note(context['annotation_id'], note_text)  # e.g. append to JSONL, sqlite3 UPSERT, etc.
    return {'success': True, 'message': 'Note saved.', 'marker': '*'}
```

If the user clicks "Cancel" in the modal, no re-call happens — core handles that for you, so plugins
don't need to special-case cancellation.

### A Visual Indicator When Core Doesn't Know Where the Data Lives (`marker` Response Field)

If a note/annotation is stored in the plugin's own storage (JSONL, its own SQLite, etc.) instead of
the `note` column, core has no idea whether a given highlight has anything attached to it — it saves
fine but there's no way to tell from the reader UI, and no way to get back to it. To solve this,
include a `marker` key in `run_annotation_context_menu_action()`'s return value; core stores that
value in the `book_annotations.plugin_marker` column and renders it **as a superscript right after
the highlight**.

- A string value (e.g. `'*'`, `'📝'`) sets/updates the marker; an empty string or `None` clears it.
- Core does **not interpret the value's meaning** at all — it only handles "show something or not,
  and what to show." The actual note content still lives only in the plugin's own storage.
- If multiple plugins set a `marker` on the same highlight, the last write wins (there's no support
  yet for showing multiple plugins' markers side by side).
- Since `get_annotation_context_menu_items()` is called fresh every time the menu opens, checking your
  own storage there to swap the menu label based on state (e.g. "Add Note" ↔ "View/Edit Note") pairs
  naturally with this.

### Sample: Highlight Notes (prompt round-trip + JSONL storage)

A runnable sample plugin implementing the contract above end to end — `get_annotation_context_menu_items`/
`run_annotation_context_menu_action`, the two-step `prompt` round-trip, and a storage pattern that
appends notes to the plugin's own JSONL file instead of touching core's database.

Sample file:

- [sample_plugins/metadata/highlight_notes_sample/highlight_notes_sample.py](../sample_plugins/metadata/highlight_notes_sample/highlight_notes_sample.py)

Notes:

- The highlight CRUD REST API (`/api/v1/books/<book_id>/annotations`,
  `/api/v1/annotations/<annotation_id>`) only requires the logged-in session, so a plugin's
  `category_tab` webview UI can call it directly via `fetch()`. Use this for bulk features like
  "export all highlights in this book" without needing the context menu at all.
- Core does not proxy actual delivery to external services (API keys, OAuth, etc.) — opening that
  service's URI scheme/webhook via `open_url` is the simplest integration path.

### Webhook Integration (Recommended Modern Flow)

The recommended modern flow is configuring webhook targets from the **Plugin Settings UI**, not from `.env`.

In addition, the scanner emits `scan.new_books_detected` automatically when new books are found.

- payload: `db_type`, `library_id`, `library_name`, `new_books_count`, `sample_titles`
- `db_type` includes `audiobook` in addition to `general`/`adult`. The audiobook scanner (`services/audiobook_scanner.py`) is a separate pipeline, but it's wired to reuse the same `on_scan_new_books_detected` hook path, so new audiobooks are detected through the same plugin hook with no extra handling needed. See [spec_scanner_logic_en.md](./spec_scanner_logic_en.md#3-audiobook-scanner-a-fully-separate-pipeline) for the internal mechanics.

### Opt-in Activation for Private Plugins (ADD_PLUGIN, beta stage)

This convention was agreed with community developers. Anyone who can see the `plugins/metadata/` directory can see any plugin's code, so a private plugin (e.g. an in-house or paid plugin) distributed only to specific operators must **stay self-inactive unless the operator explicitly opts in**.

> ⚠️ This is currently in beta and supports exactly one fixed plugin_id: **`security-bookoasis-plugin`**. Any other plugin_id is ignored, and a multi-id allowlist is not supported yet (may be extended later if needed).

- The operator sets `ADD_PLUGIN=security-bookoasis-plugin` (exactly this value) either in `.env` or under `environment:` in `docker-compose.override.yml`.
- (Optional) Without touching the settings UI, storing the `ADD_PLUGIN` key directly in the DB `settings` table also works and takes precedence over the `.env` value.
- The plugin's own code must call the API below, at the point where it decides whether to activate (e.g. inside `on_scan_new_books_detected`, `get_dashboard_data`, `search`, or similar hook entry points), to check whether the configured `ADD_PLUGIN` value exactly matches its own fixed plugin_id. If it doesn't match, the plugin must do nothing and quietly return an empty result / `success: False`.

```
GET /api/media/plugins/add-plugin-check?plugin_id=security-bookoasis-plugin
```

Example response:

```json
{"success": true, "plugin_id": "security-bookoasis-plugin", "enabled": true}
```

- This API can be called without a login session. Servers on 3.3.3 or earlier answer 401, so the plugin reads as disabled even when `ADD_PLUGIN` is set correctly. Use 3.3.4 or later (no plugin code change needed).
- It only returns whether the queried `plugin_id` matches the fixed value — it never exposes the server's configured `ADD_PLUGIN` value itself.
- This gate is independent of the existing `PLUGIN_ENABLED_{id}` DB toggle (the admin UI's on/off switch). `ADD_PLUGIN` decides whether a plugin's existence is exposed at all, while `PLUGIN_ENABLED_{id}` handles the routine on/off state of a plugin that's already allowed to be exposed.

**Sample code**: start by copying [plugins/metadata/__template_add_plugin_gate.py](../plugins/metadata/__template_add_plugin_gate.py) as-is. Its filename starts with `__`, so it's excluded from plugin auto-discovery (same convention as the other template, `__template_dashboard_plugin.py`) and will never load as a real plugin while left in place. It shows `_is_add_plugin_enabled()` calling the API above, caching the result for 60 seconds, and always failing closed (treating errors/timeouts as disabled) — and demonstrates applying the same pattern to `search`/`apply` as well as hooks like `on_scan_new_books_detected`.

### New Books Webhook Notification Example Plugin

- Path: `sample_plugins/metadata/webhook_new_books_notify/webhook_new_books_notify.py`
- Behavior: after scan completes with new books, it sends notifications to configured multi webhook targets via `on_scan_new_books_detected`
- Supported formats: `discord`, `slack`, `telegram`, `generic`, `custom`
- Note: works from plugin settings only (no `.env` required).

How to use:

1. Enable plugin `신규도서 웹훅 알림` in Settings > Plugin Settings
2. Save `ENABLE_SCAN_WEBHOOK_NOTIFY=true`
3. Set `WEBHOOK_TARGETS_JSON`
4. (Optional) Adjust `CUSTOM_EVENT_PAYLOAD_JSON`, `MAX_SAMPLE_TITLES`, `REQUEST_TIMEOUT_SEC`
5. Run a library scan

Quick test URL validation:

1. Open `https://webhook.site` and generate a temporary endpoint URL
2. Add a test target in `WEBHOOK_TARGETS_JSON` like below
3. Run a scan and verify incoming JSON in webhook.site logs

```json
[
    {
        "name": "webhook-site-test",
        "url": "https://webhook.site/your-uuid",
        "format": "generic",
        "method": "POST"
    }
]
```

Response-path validation test (httpbin):

```json
[
    {
        "name": "httpbin-ok",
        "url": "https://httpbin.org/post",
        "format": "custom",
        "method": "POST",
        "body": {
            "ok": true,
            "event": "{{event}}",
            "count": "{{new_books_count}}"
        },
        "success_path": "json.ok"
    }
]
```

Warning: do not send production secrets or sensitive payload data to public test endpoints.

### Standard Event Webhook Schema (book.new / book.read / book.finish)

For community integrations, the recommended standardized outbound event webhook contract is:

- Endpoint: `POST http://<server>/webhook`
- Events: `book.new`, `book.read`, `book.finish`
- Top-level keys: `event`, `user`, `Account`, `Metadata`

Example payload:

```json
{
    "event": "book.read",
    "user": true,
    "Account": {
        "id": 123456,
        "title": "username"
    },
    "Metadata": {
        "type": "book",
        "format": "epub",
        "title": "Book title",
        "author": "Author name",
        "publisher": "Publisher",
        "series": "Series name",
        "seriesIndex": null,
        "progress": 45,
        "totalPages": null,
        "currentLocation": "epubcfi(/6/2[chap01]!/4/2/14)",
        "addedAt": 1690000000
    }
}
```

Format constraints (important):

- EPUB/TXT do not always have stable physical pages, so `totalPages` may be `null`.
- Consumers should treat `progress` (0-100) as the primary progress signal.
- `currentLocation` should be interpreted by format:
    - EPUB: `href` / `cfi` / `spine`-based string
    - TXT: `chunk:N`
    - Fixed-page formats (PDF/ZIP/CBZ): `page:N`

Recommended consumer policy:

- Determine completion primarily by `book.finish` event or `progress`
- Treat `totalPages` as auxiliary metadata

#### `tts.ready` — Listen server pre-generation finished

On servers where the admin enabled "Listen server pre-generation", this is emitted once when a book a user requested has been fully generated.
`Account` is the requesting user; `Metadata` holds the book and the listening settings used (no progress keys).

```json
{
    "event": "tts.ready",
    "user": true,
    "Account": { "id": 7, "title": "username" },
    "Metadata": {
        "type": "book",
        "format": "epub",
        "title": "Book title",
        "author": "Author name",
        "bookId": 1234,
        "session": "general",
        "voice": "F1",
        "steps": 4,
        "speed": 1.05,
        "pieces": 2130
    }
}
```

- `session` is `general` or `adult`. Receivers decide whether adult-session notifications should leave the server.
- The same event is also sent to the human notification channels (`WEBHOOK_DISCORD_URL`, `WEBHOOK_TELEGRAM_*`, `WEBHOOK_NOTIFY_URLS`) as `[BookOasis] tts.ready`.

### Standard Event Delivery Environment Variables

Core standardized event webhook delivery is controlled by:

- `WEBHOOK_EVENT_ENDPOINT` or `WEBHOOK_EVENT_ENDPOINTS`
- `WEBHOOK_EVENT_TIMEOUT`
- `WEBHOOK_EVENT_RETRY`
- `WEBHOOK_EVENT_SECRET` (HMAC signature header: `X-BookOasis-Signature`)

Notes:

- This can coexist with plugin-level `WEBHOOK_TARGETS_JSON` delivery.
- The standardized payload is intended to let plugin/integration developers implement receivers against one stable contract.

---

## 7. Plugin Developer Release Flow (With Auto-Update)

1. After code changes, bump `plugin version` in `VERSION`
2. Verify `update_manifest` path/file list matches actual repository layout
3. Push to GitHub and confirm files are reachable under `raw_base_url` (404 resolved)
4. Run sample update from Settings > Plugin Settings
5. Verify gate behavior: update only when `current < GitHub`, block otherwise

`WEBHOOK_TARGETS_JSON` example:

```json
[
    {
        "name": "discord-main",
        "url": "https://discord.com/api/webhooks/...",
        "format": "discord"
    },
    {
        "name": "telegram-main",
        "url": "https://api.telegram.org/bot<token>/sendMessage",
        "format": "telegram",
        "chat_id": "123456789"
    },
    {
        "name": "ops-custom",
        "url": "https://example.com/hook",
        "format": "custom",
        "method": "POST",
        "headers": {
            "Authorization": "Bearer YOUR_TOKEN"
        },
        "body": {
            "event": "{{event}}",
            "library": "{{library_name}}",
            "count": "{{new_books_count}}",
            "titles": "{{sample_titles_csv}}"
        },
        "success_path": "ok"
    }
]
```

When `success_path` is set, the target is considered successful only if that JSON path is truthy.
(Example: `ok`, `result.success`)

---

## 7. Minimal Example

The two snippets below are copy-paste friendly baseline templates for both human and AI-assisted plugin development.

### Example A: Search-Type Metadata Plugin (Minimal)

```python
# -*- coding: utf-8 -*-
from plugins.metadata.base import BaseMetadataProvider


class DemoSearchMetadataProvider(BaseMetadataProvider):
    id = "demo_search"
    name = "Demo Search"
    is_searchable = True
    config_schema = []

    def search(self, db_type, query):
        q = str(query or '').strip()
        if not q:
            return {'success': True, 'items': []}
        return {
            'success': True,
            'items': [
                {
                    'title': q,
                    'author': 'Unknown',
                    'publisher': '',
                    'summary': 'Demo search result',
                }
            ]
        }

    def apply(self, db_type, book_id, item_data):
        # Real plugins should persist updates through DB gateway APIs.
        return True, 'demo applied'
```

### Example B: Dashboard Widget Plugin (Minimal)

```python
# -*- coding: utf-8 -*-
from plugins.metadata.base import BaseMetadataProvider


class MyWidgetMetadataProvider(BaseMetadataProvider):
    id = "my_widget"
    name = "My Widget"
    is_searchable = False
    config_schema = []
    update_manifest = {
        "enabled": True,
        "provider": "github-raw",
        "raw_base_url": "https://raw.githubusercontent.com/<org>/<repo>/<branch>/plugins/metadata/my_widget",
        "files": ["my_widget.py", "__init__.py", "VERSION"],
        "version_file": "VERSION",
        "version_key": "plugin version",
        "show_sample_update_button": True,
    }
    dashboard_widget = {
        "title": "My Widget",
        "subtitle": "Demo",
        "provider": "My API",
        "icon": "fa-solid fa-puzzle-piece",
        "limit": 10,
    }

    def search(self, db_type, query):
        return []

    def apply(self, db_type, book_id, item_data):
        return False, "Dashboard-only plugin"

    def _fetch_items(self, db_type, limit=10):
        return {'success': True, 'items': []}

    def get_dashboard_data(self, db_type, limit=10):
        return self._fetch_items(db_type, limit=limit)
```

If your plugin supports updates, declare `update_manifest` inside the class as shown above,
and keep `"plugin version"` in the plugin root `VERSION` file.

### Plugin DB Gateway (Recommended)

Do not open DB connections with direct `import database` in plugins.
Use provider helpers instead:

- `self.get_db_gateway(db_type)`
- `self.get_plugin_config(db_type, default={})`

Gateway methods:

- `fetch_one(query, params=())`
- `fetch_all(query, params=())`
- `execute(query, params=())`
- `execute_many(query, seq_of_params)`
- `transaction()`
- `get_setting(key, default=None)` / `set_setting(key, value)`

`db_type` must be one of `general`, `adult`, `audiobook`, `video` (empty or `None` means `general`). Since BookOasis 3.2.2 any other value (including a different case or a typo) raises `database.InvalidDbTypeError` (a `ValueError` subclass) when you query. SQLite used to treat unknown values as the general DB silently; MariaDB always failed. Passing on the `db_type` the core gives your hook is unaffected.

> **Error messages (3.2.2+)**: when a core plugin route (search, apply, widgets, context menus, etc.) catches an exception from a plugin, only a `ValueError`'s message is shown as is; other exceptions become a generic message ("The server could not process the request…"). The original stays in the server log on an `[API-ERROR]` line. Raise `ValueError("...")` or return `{'success': False, 'error': '...'}` for text meant for users.

Example:

```python
def _get_api_key(self, db_type):
    cfg = self.get_plugin_config(db_type, default={})
    return cfg.get("API_KEY")

def _count_books(self, db_type):
    gateway = self.get_db_gateway(db_type)
    row = gateway.fetch_one("SELECT COUNT(*) AS cnt FROM books WHERE COALESCE(is_deleted, 0) = 0")
    return int((row["cnt"] if row else 0) or 0)
```

### Latest books per category (3.2.4+)

For things like a home widget that shows "the latest N books in one category", query in the shape below. The `books(library_id, created_at)` index (`idx_books_library_created`, on both SQLite and MariaDB) lets the database read only the first N entries without sorting, even in large categories (measured: about 170 ms → under 1 ms in a 60k-book category).

```python
rows = gateway.fetch_all(
    "SELECT id, title, cover_image, created_at FROM books "
    "WHERE library_id = ? AND COALESCE(is_deleted, 0) = 0 "
    "ORDER BY created_at DESC, id DESC LIMIT ?",
    (library_id, 20),
) or []
```

- **Always add `id DESC`.** Books added by one scan often share the same `created_at`, so without it their order can change between runs.
- Wrapping the sort key in an expression (`COALESCE(created_at, ...)`, `DATE(created_at)`, ...) stops the index from being used and sorts the whole category.
- Asking for several categories at once (`library_id IN (...)`) in newest-first order does not benefit from this index. Query each category separately.

### Reading the category type (`content_kind`, classification criterion)

Each category (library) can carry a **type** assigned by the administrator (manga, book, magazine, ...). Plugins that search or match across categories (e.g. related works) can use it to tell which kind of category a same-titled series belongs to. The core only stores and exposes the value.

- **Storage:** `libraries.content_kind` (code string, default `'unspecified'`) and the type list `library_kinds(code, name, is_builtin, sort_order)`, one per session DB.
- **HTTP:** `libraries[].content_kind` / `content_kind_name` and the top-level `kinds` in the `GET /api/media/libraries` response.
- **Code contract (additive only):**
  - The built-in codes `manga`, `novel`, `book` and `magazine` are never deleted from the general/adult DBs and their meaning is fixed (display names can be renamed by the admin, so decide by **code**, not by name).
  - Codes added by an administrator only have meaning on that installation. **Treat unknown codes as opaque strings** (only identical codes are "the same kind"), and treat `unspecified` or an empty value as not classified.
  - Some DBs (audiobook/video) have no built-in kinds and some categories are unclassified, so never fail when the type is missing; use it for classification only when it is set.

```python
def _library_kinds(self, db_type):
    gateway = self.get_db_gateway(db_type)
    rows = gateway.fetch_all("SELECT id, content_kind FROM libraries") or []
    return {row["id"]: row["content_kind"] for row in rows}

# keep only the same-titled candidates that belong to a manga category
kinds = self._library_kinds(db_type)
manga_candidates = [c for c in candidates if kinds.get(c["library_id"]) == "manga"]
```

### Plugin Cache (Redis, Recommended)

To avoid re-calling an external API on every request, plugins can reuse the Redis instance
the core already sets up. Do not connect with `import redis` directly — use these helpers
instead. Keys are automatically namespaced per plugin ID, and on deployments without Redis
configured/reachable, these calls transparently behave as a cache miss (`None`/`False`), so
the caller always has a safe fallback to the original fetch.

- `self.cache_get(key)` → the stored string, or `None`
- `self.cache_set(key, value, ttl=None)` → `True` on success (`ttl` is the expiry in seconds)
- `self.cache_delete(key)` → `True` on success

Values must be strings, so serialize/deserialize structured data yourself with
`json.dumps`/`json.loads`.

```python
import json

def get_dashboard_data(self, db_type, limit=10):
    cache_key = f"ranking:{db_type}:{limit}"
    cached = self.cache_get(cache_key)
    if cached:
        items = json.loads(cached)
    else:
        items = self._fetch_from_external_api(limit)  # expensive external call
        self.cache_set(cache_key, json.dumps(items), ttl=300)  # cache for 5 minutes
    return {"success": True, "items": items}
```

See `sample_plugins/metadata/pixiv_ranking/pixiv_ranking.py`'s `get_dashboard_data()` for a
real example (it used to re-scrape the Pixiv ranking on every widget refresh; now cached 5 min).


### Admin Notification Problem Cards (`report_problem` / `resolve_problem`, optional)

A plugin can raise "something the admin should know" (expired token, external API quota exceeded, a book it failed
to process, ...) as a **problem card** in the top 🔔 notifications. Logging alone means the admin never sees it —
with these helpers it shows up in the same place and shape as core problem cards and disappears once you succeed again.

```python
# On failure (calling again with the same code/target only bumps the count, no new row)
if hasattr(self, "report_problem"):            # feature detection for older cores
    self.report_problem(
        "token_expired",                        # unique within your plugin (letters/digits/_ . -, max 64)
        severity="action_required",             # notice (default) / action_required (red dot)
        title="Spotify connection expired",     # wording is provided by the plugin
        detail="Press [Reconnect] to connect the account again.",
        db_type=db_type,
        target_type="system", target_id=None,   # optional: book / series / library / system (default)
        action_id="spotify_oauth_start",        # optional: button -> run_context_menu_action(db_type, action_id, context)
        action_label="Reconnect",
        message=str(error),                     # optional: raw error (kept for reference)
    )

# On the next success (no-op when nothing is open - safe to call every time)
if hasattr(self, "resolve_problem"):
    self.resolve_problem("token_expired", db_type=db_type)
```

| Topic | Rule |
| :--- | :--- |
| Stored code | Core stores `<plugin id>:<code>` with source `plugin:<plugin id>` -> never collides with other plugins or core codes |
| Grouping | One card per plugin x code (`group_key = plugin:<id>\|<code>\|-`). The **plugin name is always** prefixed to the card title |
| Targets | With `target_type="book"` + `target_id=book_id`, core fills series/category/path, groups the card by series and adds [Diagnose] to the book row |
| Action button | No new API. The existing action RPC (`/api/media/context-menu/book/plugins/action`) calls `run_context_menu_action` with `context = {source: "problem_card", group_key, problem_code, target_type?, target_id?, book_id?}`. An `open_url` in the result opens in a new tab |
| Audience | **Admins only** (not a channel for personal notifications). Admins can hide a card with [Got it]; it reappears when new targets are added |
| Cap | **1,000** open problems per plugin. Beyond that, the ones last seen longest ago are resolved |
| Cleanup | **Disabling** a plugin resolves its open problems. At server start, problems of plugins that are disabled or whose folder was removed are resolved too |
| Mass rule | The scanner-only rule (20% AND 20 in one scan) does not apply to plugin problems |
| Failures | Invalid arguments or storage errors never raise - the helper just returns `False` |

Working example: `sample_plugins/metadata/spotify_mood/spotify_mood.py` — when the user-token refresh is rejected it
raises a `token_expired` card (action required, [Reconnect]) and resolves it on a successful refresh, reconnect or disconnect.
Background: `docs/plan_unified_notification_queue.md` section 3, "Decision: plugin problem card contract".

---

### Music Album Lookup (`lookup_music_album`, optional)

In audiobook-session categories with the **'music' kind**, when an album folder has no `album.yaml`, the core asks
plugins that implement this contract for album info, in the background after scans. The plugin only looks it up;
the core stores and displays it.

```python
def lookup_music_album(self, db_type, context):
    # context = {'folder_name': '[2019] [정규] Momentary Sixth Sense [MQA]',
    #            'artist': 'あいみょん',          # album artist from song tags ('' if unknown)
    #            'track_titles': ['...', ...],    # the first few song titles
    #            'track_count': 12}
    return {'artist': 'Aimyon', 'year': '2019', 'genres': ['J-Pop'],
            'cover_url': 'https://.../600x600bb.jpg', 'source_url': 'https://music.apple.com/...',
            'summary': None}                      # only what you know; None if not found
```

| Item | Rule |
| :--- | :--- |
| Detection | Only enabled plugins that **override** the base-class default (which returns `None`) are called |
| Targets | Music-category albums with no release date and no summary (= no album.yaml info). Compilations (no album artist + several song artists) are skipped without asking |
| Pace | Every 10 minutes, up to 20 albums, **5 seconds between albums** (free APIs limit calls per minute) |
| Once | The outcome (found / not found / skipped) is stored in `audiobook_music_lookups` and never asked again. If the plugin raises, nothing is stored and it is retried next round. With no plugin installed nothing is stored |
| Display | Fills **only empty fields**: artist, summary, and cover (when there is neither a folder image nor embedded art). Never overwrites scan results |
| Several plugins | The first plugin that returns a result wins (`source` stores its id) |
| Failures | If the whole job fails, the admin notifications show it as a failed background task (music album lookup) |

Example: `sample_plugins/metadata/music_itunes/music_itunes.py` — finds albums with the iTunes Search API (no key);
Korean/Japanese artist names are matched against store spellings (앤디 → ANDY, あいみょん → Aimyon). Albums with the
same title by another artist are rejected. The default store is US (the KR store returns no album results).

## 8. Activation Flow

1. Add plugin files under `plugins/metadata/`.
2. Restart the server.
3. Go to Settings > Plugin Settings.
4. Enable the plugin and save config values.
5. If `is_searchable=True`, it appears in manual metadata search modal.
6. If `dashboard_widget` + `get_dashboard_data()` are implemented, it appears in dashboard widgets automatically.

---

## 9. Statistics Plugin Example (Same Requirements)

Example plugin: `sample_plugins/metadata/stats_dashboard/stats_dashboard.py`

Dashboard items:

1. Total: series count / book count
2. Books read (100% completed): this week 00 books / this month 00 books
3. Newly added books: this week 00 books / this month 00 books

Implementation points:

- Define `dashboard_widget` to expose the widget card
- Return the three metrics in `items` from `get_dashboard_data()` (with weekly/monthly aggregation)
- Extend behavior inside plugin SQL/logic only, without core modifications

Note:

- These statistics items (total/weekly/monthly) are defined in the plugin.
- The core only consumes shared contracts (`dashboard_widget`, `get_dashboard_data`), so changing items does not require core changes.

---

## 10. 🌐 External Domain Webview & Download API

Core-provided API for plugins that need to show an external site inside the app, or download a file from an external URL into a library.

> ⚠️ **`window.BookOasisPlugin` is the only official contract for plugins.** Even if other core functions (e.g. internal view-switching helpers) happen to be reachable on the `window` global beyond what's listed below, those are undocumented implementation details that may be renamed, changed, or removed without notice. If you need functionality that isn't on `window.BookOasisPlugin`, please file an issue instead of relying on other globals directly.

**Responsibility**: BookOasis does not provide or recommend any external domain by default. This API only works for domains **an administrator has registered** in the [Settings > External Domains] tab. The whitelist is shared by the whole server. Plugins cannot add or bypass this whitelist — registering and using a domain is entirely the responsibility of the administrator who registers it. Note that registering a domain authorizes both GET reads from it and the POST body relay described below (e.g. license requests) — make sure your user-facing guidance reflects that.

### `window.BookOasisPlugin.openWebview(url)`

Fetches the URL through a server-side proxy and displays it in an in-app modal (iframe).

```js
window.BookOasisPlugin.openWebview('https://example.com/some-page');
```

- If the host isn't in the whitelist, only an error toast is shown and nothing opens. Matching is **exact** — registering `example.com` does NOT cover `www.example.com` (treated as a different host); use a wildcard entry like `*.example.com` to cover subdomains.
- The server performs SSRF defense (blocks private/loopback IPs, re-validates every redirect hop, caps response size at 15MB), so some requests may still be rejected even for whitelisted domains.
- If the response is HTML, a `<base href="original-site">` tag is auto-injected so relative image/CSS/JS/link URLs resolve against the original site instead of the proxy. This isn't a full asset rewriter (e.g. inline `style="background:url(...)"` isn't handled), so heavy SPA-style sites may still render incorrectly.

### `window.BookOasisPlugin.downloadToLibrary(url, { libraryId, dbType, folder })`

Downloads the file at the URL, saves it into the selected library's physical path, and immediately triggers a scan to import it.

```js
window.BookOasisPlugin.downloadToLibrary('https://example.com/book.epub', {
  libraryId: 12,
  dbType: 'general', // defaults to 'general' if omitted
  folder: 'Solo Leveling' // optional: subfolder under the library root (up to 4 levels, e.g. 'Author/Series')
});
```

- Goes through the same whitelist check + SSRF defense (500MB response cap).
- Fails if the calling user doesn't have access to the target library.
- If the extension isn't one of the supported formats (`.zip .cbz .epub .pdf .txt`), the file is still saved but not imported as a book (`imported_as_book: false`).
- With `folder`, the file is saved in that subfolder (created if missing) and only that folder is scanned. Pass the series name for webtoons and other serials that keep adding episodes — without it files land in the root, and each episode's scan gets slower as the root grows. Characters not allowed in file names become `_`; `..` (`folder_traversal`), more than 4 levels (`folder_too_deep`) and paths that resolve outside the root (`folder_outside_root`) are rejected with 400.
- Returns a Promise resolving to `{ success, filename, folder, imported_as_book, warning?, scan_error? }` (`folder` is the saved location relative to the root, empty for the root).

### `window.BookOasisPlugin.getProxyUrl(url)` / `getStreamProxyUrl(url)`

Low-level APIs for when you want to `fetch()` a URL directly (or hand it to `<video>`/`hls.js`/`mpegts.js`) without opening a modal. Both check the whitelist first and return a proxy URL string (`Promise<string|null>`) — if the host isn't whitelisted, they show an error toast and return `null`.

```js
const proxyUrl = await window.BookOasisPlugin.getProxyUrl('http://example.com/data.json');
if (proxyUrl) {
  const res = await fetch(proxyUrl);
  // ...
}

// For live streams (HLS etc.)
const streamUrl = await window.BookOasisPlugin.getStreamProxyUrl('http://example.com/live/index.m3u8');
if (streamUrl) hls.loadSource(streamUrl); // or videoEl.src = streamUrl
```

- **`getProxyUrl`** → goes through `/api/webview/proxy`. The server caps the full response at 15MB in memory, so it's meant for text/JSON/small files. This is the same proxy `openWebview()` uses internally.
- **`getStreamProxyUrl`** → goes through `/api/webview/hls-proxy`. For `.m3u8` playlists, the server fetches it and rewrites every segment/key (`URI="..."`) URL inside to go through this proxy; segment (`.ts` etc.) requests are streamed through without buffering. The `Range` header is also forwarded upstream. Use this when playing an http stream from an https page (to avoid mixed-content) or when the target server doesn't allow CORS. There's no response size cap (live streams are assumed), so don't use it for regular file downloads — use `getProxyUrl` or `downloadToLibrary` instead.

Both functions check a client-side whitelist cache first so users get instant feedback without a round trip, but the server always re-validates independently as the actual security boundary.

**When you need a POST with a body** (e.g. DASH/Widevine DRM license requests — external APIs that CORS blocks the browser from POSTing to directly): the URL these functions return is just a string, so simply `fetch()` it yourself with `method: 'POST'` — there's no separate dedicated helper.

```js
const licenseProxyUrl = await window.BookOasisPlugin.getStreamProxyUrl('https://license.example.com/widevine');
if (licenseProxyUrl) {
  const res = await fetch(licenseProxyUrl, {
    method: 'POST',
    headers: { 'Content-Type': 'application/octet-stream' },
    body: licenseRequestBytes, // Widevine/PlayReady license request binary
  });
  const licenseResponseBytes = await res.arrayBuffer();
}
```

- The server relays the request body as-is to the target URL and returns the response as-is, with no caching or rewriting (both `/api/webview/proxy` and `/api/webview/hls-proxy` support this via a shared implementation).
- The request body is capped at **256KB** and the response body at **1MB** — this is meant for small payloads like license requests, not large uploads/downloads.
- If you set a `Content-Type` header on the request, it's forwarded upstream as-is.
- Same as GET, it must pass the whitelist check + SSRF defense (private IP blocking, per-hop redirect re-validation).

### `window.BookOasisPlugin.getCachedImageUrl(url)`

Converts an external image with a domain that varies per source — broadcaster logos, artist thumbnails, podcast artwork — into a local cache URL string you can drop straight into `<img src>`. Unlike the two functions above, **no whitelist registration is required** — images aren't executable content and are low-risk, and requiring per-domain registration for every image source would make this impractical (the server still blocks private/loopback IPs). It's a synchronous function, so just call it directly without `await`.

```js
const img = document.createElement('img');
img.src = window.BookOasisPlugin.getCachedImageUrl(channel.logo) || '/static/img/fallback.png';
```

- Goes through `/api/webview/logo-cache`. The server fetches the original **only once per URL**, converts it to WebP, and caches it locally (cache key = MD5 hash of the URL); subsequent requests for the same URL are served from the local file without re-fetching the original CDN.
- Response size is capped at 2MB (assumes logos/thumbnails). Not suitable for regular photos or large images.
- Returns `null` if `url` is empty or not `http(s)` (including placeholder strings like `"None"` from the source data) — always have a fallback icon/image ready.
- Reusable across any plugin that needs to pull small images from many different external domains — M3U/IPTV player logos, mp3/podcast player album art, RSS reader favicons, and more.

You don't need to implement your own download/proxy logic in the plugin's Python backend — reuse these APIs instead. See the reference implementation below for a working example.

### Reference implementation: the `gutenberg_browser` sample plugin

- Path: `sample_plugins/metadata/gutenberg_browser/`
- Registers a first-class sidebar menu via `category_tab`, and its `index.html`/`script.js` demonstrate both `openWebview()` (opens the Project Gutenberg website) and `downloadToLibrary()` (downloads a user-entered URL into a chosen library).
- See how it populates its library `<select>` via `GET /api/media/libraries?type=general`.

---

## 11. 🔗 Google Drive Copy / View-Copy Integration API (Experimental)

Exposed only in `DEVELOP=true` environments. These endpoints require an admin session (`admin_required`), so a category-level plugin's `index.html`/`script.js` can just call them with `fetch()` — same origin means the session cookie rides along automatically, same pattern as the §7 annotation REST API.

This area covers two distinct features:

1. **Batch copy (`/api/gdrive-copy/*`)** — copies an entire folder up front, decoupled from categories, using only a remote + destination folder + share link (the same API the existing "Copy from Drive" modal uses).
2. **Per-book pre-copy / view-copy (`/api/gdrive-view-copy/*`)** — the existing viewer flow that copies exactly one book the moment it's opened in a gdrive-share category, now queryable/triggerable without opening the viewer.

**Format scope (limitation)**: per-book pre-copy only applies to `zip`/`cbz`, `epub`, `txt`, and `pdf` books in general/adult libraries. Audiobooks and video courses are not covered — they run entirely separate scanner/streaming pipelines that never recognize gdrive share links at all (nothing blocks creating such a category, but it will scan 0 books). Calling `/api/gdrive-view-copy/*` with an audiobook/video `db_type` always returns `not_applicable` or an empty list.

### 11.1 Batch copy API

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/api/gdrive-copy/remotes` | GET | List writable rclone Drive remotes (`{success, remotes: [{name, usable}, ...]}`) |
| `/api/gdrive-copy/validate` | POST | `{remote, dest_path}` — validate destination reachability |
| `/api/gdrive-copy/detect-mount-root` | POST | `{type, remote, physical_path?, rclone_rc_url?}` — auto-detect this remote's local mount root |
| `/api/gdrive-copy/start` | POST | `{type, remote, dest_local_path, rclone_rc_url?, source_links}` — enqueues the copy job and returns immediately (check progress via the scanner queue status API separately) |

### 11.2 Per-book pre-copy / view-copy API

| Endpoint | Method | Description |
| :--- | :--- | :--- |
| `/api/gdrive-view-copy/libraries?type=<db_type>` | GET | Lists categories that contain a gdrive share link. Each item: `{id, name, gdrive_copy_remote, gdrive_view_local_mirror_path, configured}` (`configured` means both the remote and mount root are set) |
| `/api/gdrive-view-copy/status?type=<db_type>&book_id=<id>` | GET | Read-only status check, no copy triggered. `status` is one of `not_applicable` (not a gdrive book) / `not_copied` / `copied` / `unsupported`; `copied` also returns `local_path`/`updated_at` |
| `/api/gdrive-view-copy/prefetch` | POST | `{type, book_id}` — pre-copies that one book without opening the viewer (reuses the core `resolve_viewable_path()` directly, so locking/TTL/unsupported handling exactly matches the viewer path). Synchronous, including up to a few seconds of internal VFS-visibility polling — a plugin prefetching multiple books should call this once per `book_id` sequentially |

Example — the core of a "pre-copy unread books in this category" plugin:

```javascript
// plugins/metadata/my_gdrive_plugin/script.js
async function prefetchLibrary(dbType, libraryId, bookIds) {
  for (const bookId of bookIds) {
    const res = await fetch('/api/gdrive-view-copy/prefetch', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ type: dbType, book_id: bookId }),
    });
    const data = await res.json();
    console.log(`[MyPlugin] book ${bookId}:`, data.resolved_locally ? 'copied' : 'still pending/failed');
  }
}
```

Notes:

- Both features follow the same `.env` `DEVELOP=true` gate — on servers without that flag, every endpoint above returns 404.
- `/api/gdrive-view-copy/prefetch` triggers a real Drive API call (server-side `files.copy`), so a plugin that prefetches large numbers of books indiscriminately risks exhausting the server's `GDRIVE_API_KEY` quota (if configured) or the source share's download-abuse quota — scope prefetching to small, user-triggered batches (e.g. "just this series", tens of books at a time), not entire libraries.

---

## 💡 Tip: Handling iframe Security Constraints
When embedding external web services inside a custom plugin tab or card using `<iframe>`, you should be aware of security constraints enforced by browsers.

1. **X-Frame-Options & CSP Blockage**:
   - Websites that configure `X-Frame-Options: SAMEORIGIN` or restrictive `Content-Security-Policy` headers (e.g., Google, Naver, GitHub) **cannot** be rendered inside an iframe on third-party sites.
   - **Solution**: You no longer need to build your own proxy route — use `window.BookOasisPlugin.openWebview()` from §10 above, which already implements the proxy and header stripping.
2. **Mixed Content Blockage**:
   - If BookOasis is served over SSL (HTTPS), all iframe source URLs must also use `https://`. Unencrypted `http://` resources will be automatically blocked by modern web browsers.

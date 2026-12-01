# Console shared compositions

`shared/` is the layer between the `a13n-ui` package and the feature screens. It implements the page anatomies owned by [Console design](../../../../../spec/frontend/console-design-guidelines.md): a reader who has used one list, detail page, editor, or dialog can use all of them. This catalog describes APIs and assembly; visual dimensions and presentation rules live in that contract. Features compose these pieces and keep only their own layout in `features/<area>/<area>.module.css`.

Import from a folder barrel (`shared/page`, `shared/collection`, …), never from a file inside it. If a composition is missing or insufficient, extend the shared one and keep its API small rather than forking it into a feature.

## `shared/page`

The frame of a screen.

- `Page` — list page: optional back link, title with an optional count, one primary action aligned with the title, a one-line description, an optional `toolbar` slot, then the collection. Also hosts the `PageActions` portal. When an `Empty` inside it offers an action, the primary header actions step aside so the screen offers creation once; secondary navigation stays available.
- `PageActions` — lets a nested editor present its trigger in the page header without moving its state out of the component that owns it. Use `secondary` for navigation such as Manage providers that remains available in an empty collection.
- `DetailPage` — detail page: back link, identity `header`, underline `tabs`, and the content column. Pass `rail` to get the two-column layout.
- `DetailHeader` — identity header: avatar or brand tile, name, status pill, an inline edit affordance, the key chip with copy, the one-line description, and the primary actions at the right.
- `DetailLayout` — the content column with an optional sticky summary rail. Use it directly when an editor owns the `<form>` element that must wrap both the content and the rail.
- `Rail`, `RailSection`, `RailRow`, `RailNote` — the quiet summary groups inside the rail: a quiet sentence-case heading, then label and value rows.
- `useTabParam` — reads and writes the active tab through `?tab=`; the first tab is the default and never appears in the URL.
- `Section` — a titled group on a surface: title, description, optional actions at the right, and the section body. The region is labelled by its heading. The editor separates sections through the spacing defined by the design contract.
- `Panel` — the side panel that inspects one row without leaving the collection: a header with the identity and its actions, an optional tab strip, a scrollable body, and a drag handle at the left edge. `inline` places the same anatomy in a layout slot its owner sizes, so a panel that reads beside a transcript never covers it; pass `width` and `onWidthChange` to own that width.
- `SaveBar` — the floating bar for draft editors: a pulse dot, what changed, the consequence of saving, an optional note field, Discard, and Save. It is a `type="submit"` control, so it belongs inside the editor's form.

## `shared/collection`

Everything that renders many resources.

- `ResourceTable` — the one table anatomy. Columns declare `label`, `tone`, and `render`; the first column is the identity. `onRowActivate` makes rows clickable and keyboard-activatable; `rowMenu` adds the trailing overflow menu column, which stays visible on touch devices. Set `rowMenuVisibility="always"` when actions must remain discoverable without hover.
- `ResourceIdentity` — the identity cell: an identity tile and name, one line of secondary text, and the reference popover for identifiers. Re-exported here because it is a table concern as much as an identity one.
- `Toolbar` — bounded search input with a leading icon, then filters, then secondary actions at the right. `searchLabel` names the field; `searchPlaceholder` adds the hint when the field accepts something more specific.
- `ArchivedFilter` — the toolbar chip that adds archived items to a head list (agents, skills) of open ones.
- `CollectionFooter` — result count at the left, pagination at the right.
- `Pagination` + `useCursor` — server-side Previous/Next over an opaque cursor. Pass the list's filters: a cursor belongs to the filters that produced it, so any other filters start at the first page.
- `Empty` — centred empty state on a surface: icon tile, title, one line, and the primary action.
- `ListRows`, `ListRow`, `ListRowsEmpty` — surface rows for lists that live inside a section or an editor: icon tile, name plus secondary line, an optional trailing control, and row actions.
- `ResourcePicker` — the popover picker that attaches workspace resources to something: search, checkbox rows with selected items first, and a footer that counts the selection and links to the managing page.

## `shared/feedback`

State that the user has to read.

- `StatePill` — maps a domain state to a semantic `StatusPill` and translates it through `state.<value>`. This is the only status affordance in the console; feature pills delegate to it rather than picking their own hue.
- `ErrorNotice` — inline, beside the form or collection that owns the failure, with an optional retry.
- `ErrorToast` — for isolated action results; it self-dismisses with its owner.
- `ErrorPage` — reserved for views that cannot function at all.
- `Loading` / `InlineLoading` — skeletons that preserve the destination's layout (`page`, `table`, `cards`, `form`, `detail`, `list`, `code`). Spinners (`status`) are reserved for gates and explicit actions.
- `Timestamp` — absolute or relative time with the full value in the title.

## `shared/forms`

Fields and form chrome that several features share.

- `FormActions` — the Cancel and submit pair at the end of a form. `variant="outline"` keeps a secondary submit row from competing with the screen's one filled primary; `leading` carries a control at the left, such as Enabled; `beforeCancel` holds a secondary action immediately before Cancel, such as provider deletion; `dismiss` turns the footer into the single Close a read-only dialog offers.
- `TextAreaField` — long-form text on the soft surface textarea; `code` switches to the monospace family, `maxLength` and `disabled` pass through, and read-only mode renders a `ReadOnlyField` whose content retains the soft surface.
- `JsonView`, `CodeBlock` — bounded, scrollable code surfaces.
- `ByteSizeField`, `DurationField`, `UnitNumberField` — quantity editors that keep canonical wire numbers, with formatted read-only values. `ByteSizeInput`, `DurationInput`, and `UnitInput` supply the same control for custom rows. Use `quantity.ts` to format standalone facts and exact tooltips.
- `SchemaFields`, `withSchemaValues` — fields generated from a JSON schema. A field is named by the property that holds it; a referenced schema's type name is never used as a label.
- `HeaderFields`, `serializeHeaders` — extra HTTP header rows.
- `FormSection` — configuration groups with a heading outside one outlined field body and an optional `actions` slot beside the heading. Peer groups are separated by whitespace. Single-value fields use aligned label/control columns; `formSectionStyles.fieldRows` reuses that layout in an unbordered nested editor. Repeated column editors can retain their table-like layout with `data-field-layout="stacked"`.
- `DateTimeField`, `ImagePicker`, `FileUpload` — the non-text controls.
- `filter-popover.module.css` — compact filter form composition: one popup inset, aligned date rows that stack when narrow, preset actions, and a quiet footer without an extra framed section. Used by time ranges, session filters, and trace filters.
- `ProviderEnabled`, `ProviderKeyLink` — provider editors. The enable switch is a settings row, so it sits in the editor's group beside the credential row.
- `useSuggestedName` — a name that follows selections until the user edits it.
- `validation` — the shared Ajv instance and the console's validators.

## `shared/dialogs`

Overlays and the state behind them.

- `Confirm` — destructive confirmation: it names the resource and labels the action with its verb.
- `ConflictNotice` — concurrency recovery: a saved resource moved underneath the draft (412), or a create could not be confirmed. One explanation and the two ways out — reconcile with the server, or continue with the draft.
- `useResourceRows` / `useResourceEditorState` — the pair that opens a row's editor as a modal and returns focus to the row that opened it.
- `useMountedModal` — keeps a conditional editor mounted through its exit transition; pass `modalProps` to the overlay and use `close` for Cancel or completion. The owner removes it only after the transition finishes.
- `ResourceModalTitle` — a name, an optional `ResourceKeyChip`, and the reference popover, for editor titles. Pass `icon` to frame a brand mark beside the name, the way a creation step does.
- `BrandTitle` — brand mark plus title, used by the second step of a catalog-first creation flow.
- `CatalogTiles` / `CatalogTile` — the tile grid for a small, fixed catalog.
- `DirectoryList` / `DirectoryGroup` / `DirectoryRow` / `DirectoryEmpty` — the searchable, grouped list for a large catalog. A `disabled` row stays visible and legible but cannot be chosen.
- `CatalogStep` — the chosen step: a way back to the catalog, then the form.

## `shared/files`

Text files addressed by path, such as a skill package or a memory.

- `FileBrowser` — independently scrolling explorer/reader panes, a resizable/collapsible desktop explorer, and narrow list → file → Files navigation. Pass `fullHeight` when the enclosing page bounds the workspace, `initialFile` for a document deep link, and `marker`/`fileMenu` for domain annotations/actions. External changes to `selected` open the document on narrow screens.
- `FileHeader`, `FileBody`, `FileText`, `FileNotice` — place `FileHeader` inside every workspace document; it composes the workspace navigation, path, optional byte size, Markdown preview/source toggle and file actions in one toolbar. `FileBody` bounds the document; Markdown scrolls there and source owns its virtualized scroll surface. `FileText` renders safe Markdown or full source through `TextReader`.
- `TextReader` — lazy, read-only CodeMirror source or full-context comparison (`before` and `text` are complete raw strings). It owns line numbers, newline metadata, exact source copying, wrap, responsive split/inline diff, unchanged-context collapse and change navigation. Reading options preserve position. Use `Patch` below when only bounded unified hunks are available.
- `fileTree`, `isMarkdown`, `markdownBody` — the tree built from paths, directories first; a preview renders Markdown without its frontmatter.

## `shared/diff`

- `Patch` — editor-style diff rows with line numbers, aligned before/after panes at reader widths of 680px or more, inline rows below that width, word-level change highlights, and explicit omitted-context/final-newline markers. Accepts complete or bounded unified hunks; `expanded` lets `FileBody` own scrolling and optional `beforeLabel`/`afterLabel` name the compared versions.

## `shared/time-range`

- `TimeRangePicker` — preset windows or a custom start and end. Presets stay relative; the caller resolves them when querying. Set `maxDays`, and optionally `earliest`, to match the available data.
- `RefreshButton` — reload the current view and display its pending state.
- `presetLabels`, `formatDuration` — shared labels for windows and elapsed time.

## `shared/identity`

How a resource presents itself.

- `IconTile` — the surface tile that frames an icon, avatar, or brand mark.
- `avatarTint`, `nameInitials` — the fallback identity for a resource with no image: a tint of a hue hashed from its identifier and initials from the first and last word of its name.
- `ResourceIdentity` — name, tile, and secondary line; see `shared/collection`.
- `ResourceReference` — the hash affordance that reveals the ID, key, and any related identifiers, each with a copy button.
- `ResourceKeyChip` — the key chip beside a detail-page title.
- `CopyButton`, `Identifier`, `CopyableId`, `CopyableResourceKey` — copyable identifiers; identifiers use the shared supporting-text treatment.
- `ProviderIcon` — the brand or built-in mark for a provider type.
- `ScopeBadge` — workspace versus organization ownership.
- `ResourceEditorButton` — the create-or-edit trigger for a resource modal.

## `shared/` root

Infrastructure with no visual surface: `api.ts` (typed request helpers and pagination), `idempotency.ts`, `download.ts`, `paths.ts`, `time.ts`, `local-date-time.ts`, `markdown.tsx`, `cost.ts`, `unknown.ts` (the one mark for a value the service never reported), `authorization-link.tsx`, `configuration-summary.tsx`, and `shared.module.css` — layout utilities (`stack`, `form`, `twoColumns`, `filters`, `cardGrid`, `card`, `muted`) that feature screens reuse.

## Page anatomies

**List page.** `Page` (back link, title and count, primary action, description) → `Toolbar` (search, filters, secondary actions) → `ResourceTable` with `ResourceIdentity` in the first column, `StatePill` for status, and `rowMenu` for row actions → `CollectionFooter` with `Pagination`. `Empty` replaces the table when the collection is empty; a search with no matches keeps the toolbar.

**Detail page.** `DetailPage` (back link, `DetailHeader`, underline tabs bound to `useTabParam`) → `Section`s separated by whitespace, optionally beside a `RailSection` stack. Sections that list items use `ListRows`; sections that edit values use fields.

**Editor with drafts.** A `<form>` wrapping `DetailLayout` (content plus rail) and `SaveBar`. Edits accumulate in a draft hook; the save bar states what saving will publish and offers Discard.

**Dialog.** `ModalFrame` sized for the content under [Dialogs and Provider Editors](../../../../../spec/frontend/console-design-guidelines.md#dialogs-and-provider-editors). Creation starts with `CatalogTiles` or `DirectoryList`, then `CatalogStep` with a `BrandTitle` for the chosen brand, `FormActions` in the sticky footer, and `ErrorNotice` beside the fields that failed.

**Settings page.** The contextual settings layout, then `SettingsSection` and `SettingsRow` from `a13n-ui`: groups on a surface, hairlines between rows, the control at the right. Groups are separated by whitespace, never by a hairline, and a screen that reads as settings uses this anatomy even inside a detail tab.

Shared switches that live in `a13n-ui` rather than here: `SegmentedControl` for an in-place view or mode change (skills preview, environment Fields/JSON, trace payloads, diff layout, dialog modes) — the console never re-implements it locally.

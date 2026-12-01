# Console Design Guidelines

## Scope

This document owns Console presentation. The [shared design system](design-system.md) owns common primitives and accessibility; [Console](console.md) owns behavior and authority. The [composition catalog](../../frontend/apps/a13n-console/src/shared/README.md) documents implementation APIs. Harness has its own design contract.

Console is a quiet management and execution interface: names, status and the next action lead; identifiers and diagnostics remain secondary. Resource screens share list, detail, editor and settings anatomies.

## Surfaces and Type

Use cool neutrals: grouping fill about 3–4%, hairlines about 6–8%. Radii: groups/dialogs/empty states 12px, popovers/menus 10px, rows/controls/tiles 8px, chips 6px, pills fully rounded. Configuration groups use canvas and one subtle outline; nested content adds no frame. Dark mode preserves these roles.

System sans-serif uses 13px interface text and 14px prose at 1.6 line height. Regular weight is 400; interface emphasis is 500, with slightly tightened title tracking. Use only the needed roles, without fractional local sizes.

| Element                    | Size / weight | Color     |
| -------------------------- | ------------- | --------- |
| Page title                 | 24px / 500    | text      |
| Dialog title               | 17px / 500    | text      |
| Section title              | 15px / 500    | text      |
| Row name                   | 14px / 500    | text      |
| Field label                | 13px / 500    | text      |
| Body, table cells          | 13px / 400    | text      |
| Page and section summaries | 13px / 400    | secondary |
| Help text, metadata        | 12px / 400    | secondary |
| Table headers              | 12px / 500    | secondary |
| Rail and group headings    | 11px / 500    | secondary |
| Identifiers, keys, URLs    | 12px / 400    | secondary |

`StatePill` maps domain states to semantic variants (6px dot + 12px medium label; settled untinted, attention 10–12% tint). Markdown links use signal color, medium weight, and persistent underline.

Same-origin Agent and Run detail links in Markdown render as compact neutral resource chips (14px type icon, 13px medium name, 12px trailing chevron, surface fill, inset hairline, 6px corners, min height 26px), replacing `Agent:`/`Run:` visual prefixes while preserving them for assistive technology and keeping query/fragment navigation intact. Findings text uses this compact chip for all Markdown links (external destinations use a globe and external-link arrow); outside Findings, other links keep ordinary link styling.

## Page Anatomy

| Surface      | Composition                                                                                                                                                                                                                                                 |
| ------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| List         | Nested back link → title/count and primary action → one-line summary → search/filter/action toolbar → collection → count/pagination footer. Max width 1280px, top inset 32px, fluid side gutters 20–48px; reserve scrollbar space. Search is at most 300px. |
| Detail       | Back link → identity header with 44px image, name, status, edit, copyable key, summary and actions → underline tabs → content, optionally beside a 256px sticky rail. Max width 1280px; sections have 13px descriptions and 32px separation.                |
| Draft editor | Floating bottom-center save bar: pulse, Unsaved changes, consequence, optional note, Discard and Save. Autosave instead shows status beside its control.                                                                                                    |
| Settings     | Context navigation with search and Back to workspace; centered 1040px column. Aligned headings, outlined groups, left label/explanation, right control and internal hairlines. Headings sit outside groups, separated by whitespace.                        |
| Empty        | Centered 40px icon tile, 15px title, 13px explanation and one primary action; omit its duplicate in the header. No search matches uses a compact message and retains the toolbar.                                                                           |

Narrow pages keep reading width: actions wrap below the title; search and filters shrink or wrap without all becoming full-width. Header/toolbar controls remain 32px with 13px labels and usable touch targets. Skeletons retain these gutters and geometry.

## Collections

Use `ResourceTable` with page scrolling, never a nested fixed-height list. Keep toolbar and pagination outside its thin rounded frame. Header: light neutral fill, 40px height, 12px medium secondary text. Rows: 52–60px, hairline separation and 3–4% hover fill.

Identity leads with a 32px image, 14px medium name and one supporting line. Avatars inside resource icon tiles fill the tile and inherit its corner radius; glyph icons retain their inset. Other cells use 13px; timestamps and identifiers use 12px secondary. Numeric comparisons align right with tabular figures; timestamps align left. Trailing overflow actions remain available on touch. Picker rows replace images with checkboxes and place selected items first.

Search and filters cover the collection, never just the loaded page: query the server or fetch the complete collection if filtering locally. Long collections paginate with count and Previous/Next.

## Forms and Fields

Groups follow identity, connection/storage, behavior and advanced controls. Use a 15px medium heading outside a 12px-radius outline, 16px insets/field gaps and 24px between groups; narrow insets are 14px. One or two related fields need no extra heading. Nested groups add no frame; opening them preserves the draft.

| Field                                     | Layout                                                                                                           |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------- |
| Single text value / short read-only value | Aligned label and control columns; description/validation beneath the control                                    |
| Boolean, choice or short number           | Label and explanation together at left, control centered at right; switches remain beside text on narrow screens |
| Long text / JSON                          | Label above, full writing width; borderless soft surface with bounded internal scroll                            |
| Choice trigger                            | Content width within readable bounds, one trailing chevron; long selected names truncate, menus may be wider     |

Measured values use one bordered amount-and-unit control or an unboxed formatted value when read-only. Unit pickers keep the typed amount and reinterpret it in the chosen unit. A blank input instead re-expresses its default in the chosen unit without saving an override. Conversion preserves the canonical wire unit and rejects loss of precision.

Schema choice fields occupy the full row because their label and control already form two columns. Below 420px of container width, choices stack their label, control and explanation; short numeric fields may still share a row.

Labels are 13px medium; help is 12px secondary. Question-mark help controls sit immediately beside their labels, with both centered against the field control; they do not occupy the far edge of the label column. Validation names the correction without discarding input. Optional labels say “(optional)”; required fields have no asterisk. Schema fields use property names, not schema type names. Read-only long content retains its surface; short values have no box; model values retain brand, name and key.

Section titles, subsection titles and field labels use a 20px line height, with 1px between the title or label and its description. Adjacent action buttons do not increase the title line's height.

Disclosure headers and catalog rows keep their geometry on press; use color feedback without scaling. Embedded transcript disclosures retain an outlined boundary and 12px content insets.

Inputs are 32px (36px below `sm`) with 8px corners. Header/toolbars use 32px controls, section/footer actions 28px, extra-small icon buttons 24px; peers share heights. Compact filters omit the visible label column. Narrow layouts stack when controls cannot fit.

Use primary, outline, ghost and destructive button roles; a subordinate form submit uses outline. Save/Cancel stay right, staged Enabled left, connection feedback above. Menu actions have aligned icons; destructive actions sit last after a separator. Consequential deletion uses confirmation.

Segmented controls switch in-place modes, never navigation: soft track, elevated active segment, medium labels, no outline. Small is 28px/12px; default 32px/13px. Unavailable choices remain disabled rather than hidden.

## Dialogs and Provider Editors

Dialogs are 520px for standard forms, 640px for complex forms and 880px for comparisons; header type is 17px title/13px summary, with 16px field gaps. Keep step height stable, advanced controls disclosed and footer actions reachable. Catalog-first creation uses tiles or a searchable list, then a brand-marked setup step.

Ordinary Console modals dismiss from the topmost backdrop without activating the page or submitting. Pending requests continue independently of dismissal; operation-specific safety constraints remain in [Console behavior](console.md). Entry/exit uses 120ms ease-out opacity, without slide/scale; retain content until exit finishes. Reduced motion removes transitions.

Provider editors group Basic information, Credentials and Configuration, omitting empty groups. Credentials link to their issuing page; Saved/Not configured states expose Replace/Add without destroying saved values on cancellation. Optional non-secret settings disclose in place. Check connection feedback sits above Enabled (left) and Delete/Cancel/Save (right). Delete confirms the resource, shows actionable reference refusals and bounds environment-reference previews. OAuth has separate progress and recovery.

## Text Files and Diffs

Memory, Skill and candidate readers share one file workspace. Desktop has independently scrolling explorer and reader panes with a keyboard-resizable divider and an explorer collapse control. Narrow screens show the file list or the selected document with a Files back action. The keyboard tree has one roving tab stop and supports arrows, Home and End. A single compact path toolbar owns document identity and file actions; secondary actions use named icons with hover titles.

Source and complete before/after text load through a lazy, virtualized code reader. Long lines wrap by default with an explicit toggle; each unwrapped pane retains horizontal scrolling. Copy file uses the exact raw source. Blank lines, line endings and missing final newlines remain observable. Markdown source/preview is a file-reading choice, separate from Diff/File inspection. Diffs use aligned before/after panes when the reader has room and an inline comparison when narrow, with an explicit layout choice on wide readers. Quiet line numbers, change signs, semantic row backgrounds and stronger word-level highlights identify changes without color alone. Unchanged areas can collapse or expand; changing reading options preserves the reading position. Bounded history patches retain explicit omission markers rather than claiming complete content.

Candidate review occupies a dedicated full-height page. Status and whole-candidate Apply lead; task context, sequence details and destructive actions remain secondary. The explorer offers changed/all files, A/M/D status and reversible check-circle review marks. Previous/next file and previous/next change remain separate controls. The main apply action and destructive confirmations retain text labels. Full replacement lists target-only deletions, concurrent overwrites and restorations before acknowledgement.

## Conversation Rendering

### Chat

The compact session header contains identity, status, view switch and actions; session ID is copied from the actions menu. Narrow headers put view controls on a second line. The transcript is centered at 760px.

User messages are right-aligned soft bubbles. Agent prose sits beneath a small avatar and model/brand line with override count, opening captured configuration. Work, prose, notices and actions share the avatar's left edge. One quiet tool summary expands compact rows. Working uses the animated a13n mark at the next step; completed name lines show duration. Finished answers offer Copy and Create branch; waiting answers omit those actions.

### Debug

Debug is an execution log without avatars, bubbles or reply prose.

| Region       | Presentation                                                                                                                                                                              |
| ------------ | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| Run card     | Soft border, 12px radius and gap. Header: caret, 14px semibold name, status and secondary actions; actions become glyph-only when narrow. Closed cards retain input preview and duration. |
| Run figures  | Named start time to seconds, duration, calls, tokens, cache and cost; monospace values, identifier last                                                                                   |
| Log          | Faintly tinted 64px time gutter, steps and fixed cache/token/duration columns. Below 560px retain time, step and duration.                                                                |
| Agent line   | Name, monospace version, model/brand and override count, opening captured configuration; below 560px retain model and count                                                               |
| Input/output | Expand beneath their row; bound long content with fade and Show all. Output has Markdown/Raw and copy or structured rendering.                                                            |
| Step         | 13px category glyph, 13px medium name, secondary subject, monospace figures. Exceptions replace the glyph; completed steps add no status mark. Tool names may be monospace.               |
| Hierarchy    | Model requests contain emitted records, including replies, under 1px depth guides aligned to the parent glyph. Faint hairlines separate top-level entries.                                |
| Open record  | Selected band aligned beneath its name: 11px labels, elevated code, semantic patch colors, collapsed request summary; raw payloads use named dialogs                                      |

Lifecycle lines name outcome and reason; finished runs end with Run completed. Chat tool rows retain the same names, glyphs, subjects and inspectable detail. Debug inbox and wait answers use cards aligned with runs.

### Configuration, Recovery and Details

Captured configuration reuses the agent editor read-only, with agent/version/overrides above sections and Overridden badges on affected groups. Chat failures use a quiet danger notice with title, explanation and Error details; stopped runs use neutral tone. Earlier failures remain visible; only the latest stopped run offers Resubmit.

Run Details leads with agent/duration/timestamps; identifiers and trace links sit behind References. Usage is a model table on wide dialogs and labeled two-column figures when narrow. Policy, mounts, tools, lineage and raw metadata disclose quietly; attempts remain visible. Environment variables are static pairs with explicit empty states.

### Run Navigation and Composer

With multiple runs, Debug at widths ≥1000px uses a 1440px page and 240px sticky run index. Two-line entries show status, name, input excerpt and monospace cost/calls/duration columns. Sticky metric headings sort either way; Order restores chronology. The scrollbar appears on hover. Narrow layouts use a pinned previous/next/list pill. Earlier runs and Later runs are quiet full-width pagination rows with directional chevrons, also used in the narrow menu.

The floating composer has a borderless editor, left attachment/options and round right Send. For ordinary messages Cmd/Ctrl+Enter sends; Enter and Shift+Enter insert newlines. Realtime uses the same editor and shortcuts. Its round waveform button becomes Hang up during a call. Interrupt response appears immediately to the left of Hang up when the connected model supports manual interruption. Run options use one column with primary model fields and an instruction switch above collapsed groups. Expanded groups match Agent details; the instruction editor appears only when enabled. Changed options mark the composer with a dot. Keep Restore defaults left and Cancel/Apply right, with independent body scrolling.

## Navigation and Motion

The tinted borderless sidebar has a workspace switcher, 32px rows with 8px corners, 11px medium group labels and bottom account menu. Below the account identity, appearance uses a labeled horizontal three-choice control with a soft track and elevated selected segment; Settings and Language follow below a separator. Selected fill and duotone icons identify the active item without changing text weight; expanded groups highlight their selected child. Hover uses 2% foreground in light mode, 3% in dark, weaker than selection and table headers.

The Memories submenu lists Collections (standalone memory resources) before Spaces, and the parent Memories link opens Collections. Sidebar logos, workspace/account avatars and navigation icons share one vertical centerline; trailing chevrons and header controls share another. Labels keep a common start edge regardless of icon size. Collapsed desktop navigation uses an icon rail with tooltips. Below `lg` (1024px), navigation and contextual settings use a drawer and an always-visible menu control aligned to the page gutter. JavaScript queries match CSS breakpoints with no gap. Content gutters remain fluid; increasing width never forces a table back to stacked rows. Routes, including settings, name themselves in the document title.

Disclosures and carets share 150ms ease-out motion. Buttons use slight press scaling (0.97) with pressed fill; reduced motion keeps only fill. Neither press nor selection moves neighboring content or changes type weight. Dialog motion remains opacity-only.

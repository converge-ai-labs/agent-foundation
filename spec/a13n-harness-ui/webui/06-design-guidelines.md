# Harness WebUI Design Guidelines

## Scope

This document owns Harness presentation. The [shared design system](../../frontend/design-system.md) owns common primitives and accessibility; [workbench interaction](04-workbench-interaction.md) owns behavior and state. Harness shares Console’s control density, emphasis and hover treatment while retaining its own workbench layout.

Harness adopts the shared `a13n-ui` cool-neutral palette, Indigo signal, typography scale, and elevation roles directly. Settings supply the grouping and label/value language across editors, dialogs, Activity and chat options.

## Geometry and Type

| Role                                                                      | Baseline                                                 |
| ------------------------------------------------------------------------- | -------------------------------------------------------- |
| Relationship spacing                                                      | 4, 8, 12, 16, 24, 32, 48, 64px                           |
| Default and small buttons / menu rows                                     | 32px and 28px / 32px                                     |
| Sidebar rows                                                              | 32px high; 2px between adjacent fills                    |
| Touch targets                                                             | At least 44px; determined by pointer capability          |
| Radius: chip / control and row / group and overlay / composer             | 6 / 8 / 12 / 16px                                        |
| Reading width: saved conversation / New chat / settings                   | 760px / 760px / 760px                                    |
| Standard form dialog                                                      | 520px (`md`) / 640px (`lg`) wide; shared `a13n-ui` inset |
| Field groups / page sections                                              | 16 / 32px gaps                                           |
| Default type: navigation / interface / prose / composer / code / terminal | 13 / 14 / 15 / 16 / 12 / 13px                            |
| Type: secondary / UI label / dialog title / page title                    | 12 / 13 / 17 / 24px (scaled from interface baseline)     |
| Weight                                                                    | 400 regular; 500 headings and emphasis                   |
| Line height: prose / large heading                                        | About 1.65 / 1.1–1.3                                     |

Use the existing system sans-serif and monospace stacks. The six independent sizes are viewer-local preferences under [Appearance](04-workbench-interaction.md#appearance); interface titles and secondary text scale from the interface baseline. De-emphasize supporting text through color or weight. Heading levels must be visibly distinct. Narrow touch editors retain at least 16px effective input text to avoid focus zoom without changing the stored size; narrow desktop windows retain compact controls. Navigation rows grow when needed to fit their text while retaining action space and touch targets. Appearance preferences leave browser root font size, zoom, spacing and layout widths unchanged.

Spacing expresses relationships: within an item < between peers < between groups < outer breathing room. Semantic levels differ clearly, usually by about 1.5× or more; this is not a multiplier for every phone gutter. Optical offsets, hairlines and control geometry are separate from relationship spacing.

Labels sit closer to their content than the preceding group. Group insets accommodate internal spacing; peer groups have at least that much separation. Divider whitespace is balanced. One container owns each inset. Equivalent rows share heights; wrapping adds only the space required.

## Color, Borders and Hover

Use the shared `a13n-ui` theme tokens directly, including their light and dark cool-neutral surfaces, Indigo `--signal`, raised/overlay/floating elevations, and border tones, rather than local shades.

Placeholder text uses a quieter theme tone than secondary labels across composer, form and search inputs. Entered text retains normal contrast; increased-contrast settings strengthen placeholders.

Navigation rows and list items use flat fills: hover mixes 2% foreground in light mode and 3% in dark mode; selection uses 7%. Navigation and disclosure triggers keep their geometry on press; ordinary action buttons may scale slightly. Shared `a13n-ui` buttons, inputs, popups and dialogs retain their native primitive styling, subtle borders and elevations. Transcript disclosures use subtle hover fills and visible resting carets without heavy enclosing boxes.

Floating menus, popovers and dialogs retain shared `a13n-ui` overlay and floating shadows. The tinted sidebar is borderless. Borders identify controls, floating boundaries or dense row separation; ordinary grouping uses space and tone. Avoid nested frames. Where rounded surfaces are nested, inner radius is outer radius minus inset, bounded at zero.

## Alignment and Identity

Titles, text starts and trailing controls follow a few shared axes. Same-row text, icons and controls are optically centered. Short values stay compact; long paths wrap or move below labels before columns become unusable.

The workbench header keeps Project and chat titles on one line. Chat titles have a bounded reading width even on wide screens and ellipsize further as space narrows; actions retain their space. A truncated Project name keeps its separator visible, and narrow layouts omit the Project breadcrumb. Hover exposes the complete names; chat actions retain the full-title Rename field for keyboard and touch. The browser document title uses a bounded preview. These display limits never rewrite saved titles.

Navigation icons are 16px; disclosure carets are 12px. Model logo and name remain adjacent everywhere, including selectors, settings and usage attribution, using the shared brand registry and fallback. Transcript preparing/working uses the animated a13n logo with reduced-motion support.

Reserve space for appearing actions and carets. Hover, loading and expansion never shift labels or resize targets. Keyboard focus stays visible; touch retains usable affordances without hover.

## Navigation

**New** has one leading plus; **Search** and **Inbox** share its text start; the Inbox unread count is a neutral trailing count. The sidebar **Projects** heading uses sentence case at the navigation size and medium weight in the secondary tone; Project groups carry no bucket captions. Project headings order their actions as menu, then plus, like the **Projects** heading. A Project's new-result count is a small tinted badge beside its name. A chat row carries at most one trailing mark, in the order live state, active worker count, unread badge, star. Project and chat rows retain the thin gap between fills. Brand, page title and header actions share a vertical center.

A Project's leading folder becomes a small caret only while hovered; pointer leave restores the folder even when expanded, selected or focused. Focus uses the normal ring. Coordinator and ordinary chat titles use the same regular weight and text start, whether or not the Coordinator shows a disclosure. When present, the worker disclosure sits in the icon column; expanded worker titles align with the Coordinator title beside a light section line (see [Coordinator Entry](04-workbench-interaction.md#coordinator-entry)). Coordinator rows follow the same trailing-mark priority and hover-to-actions swap as ordinary chats. Project and Coordinator disclosure carets share the same horizontal center as the folder and navigation icons.

Rows drag directly without a grip icon. Use a compact preview and thin insertion indicator; surrounding rows stay stationary until drop and dragging does not activate them. [Entry and Navigation](04-workbench-interaction.md#entry-and-navigation) owns ordering, transfer eligibility, keyboard alternatives and resize limits. Narrow layouts use the drawer.

## Conversation and Composer

### Reading and Execution Details

Saved conversations and New chat use a centered column capped at 760px with symmetric gutters; transcript, Activity row and composer share an axis. Left navigation retains its existing layout and controls. User bubbles fit content within a bounded width using the shared `16px 16px 6px 16px` surface bubble. User messages and intermediate and final assistant prose share primary text color, the conversation size (15px by default) and 1.65 line height. Markdown tables follow that size; heading levels use 1.5, 1.25, 1.125 and 1em at weight 500. Inline code stays relative to surrounding prose. Code blocks and line numbers use the independent code size; their toolbar labels use the compact metadata scale. Interface labels and tool rows retain their compact scale. Tool and Thought labels use quiet secondary text with subtle hover fills.

Execution stretches stay collapsed by default behind their single-line tool overview while tools run and behind **Worked** or **Worked for …** once settled, leaving all assistant prose in the conversation, under the [conversation contract](04-workbench-interaction.md#conversation-and-shared-composer). On desktop, when trailing thinking streams non-empty text in an active execution stretch (or settles with no running tool), an unboxed `144px` live-scrolling thinking preview sits directly beneath the single **Thinking** trigger with soft top and bottom edge fades, disappearing as soon as a tool call starts, the work log is opened, or the turn settles; mobile keeps its compact preview trigger and opens the full-screen reader only on demand. Omit **Work log**, tool-count summaries and tool elapsed times. Recorded Run/Thought timing uses muted tabular figures. While a thought streams or a tool call is pending, a bright highlight sweeps across its label and the corresponding execution preview. Routine pending calls use the highlight alone. Tool rows and group summaries omit receiving, waiting and running status labels, counts and pulsing dots. Settled steps, reduced-motion preferences and forced colors use static text. Assistant prose, execution labels and the preparing or working logo align with the leading edge of the composer frame.

**Thought** is an unboxed disclosure that stays collapsed for settled and historical entries. Inside an expanded work log or active subagent live output, a trailing **Thinking** block with non-empty text opens automatically, grows to 144px, and tails incoming deltas inside a keyboard-accessible region with soft top and bottom edge fades until the next step arrives or execution settles, respecting viewer scroll and toggle overrides. Conversation disclosures have no leading category icon: use a trailing 12px caret on hover/focus, visible without hover on touch. Keep label and hit-area geometry stable.

Input, output, commands, changes and errors remain inspectable in ordinary mode; Debug is not required for essential details. Preserve formatted/raw views and exact-source copy. Single-call summaries identify the target without repeating the operation heading inside. Output previews use compact headers and quiet surfaces, without nested decorative rails. Expansion preserves reading position and width.

### Composer and Usage

Keep the editor above a single action row: attachment, Chat options, active draft modes, then the right-aligned Model, microphone when available, and Send. Reserve one line for input even when the draft is empty. Avoid accumulated editor gutters, oversized action backgrounds and a disproportionately large Send button.

Active draft modes appear as **Coordinator**, **Goal**, and **Worktree** buttons with regular-weight labels and a quiet, neutral selected tint. Select a button to turn off its mode. Narrow composers show icons with accessible names and help, leaving room for the Model, microphone and Send. Touch retains 44px targets without enlarging the visible buttons. Dictation temporarily replaces the action controls without changing the selected modes.

While Send waits on a readiness check, its disabled control explains why and loading indicators stay inline. For ACP option loading, refresh and updates, the spinner belongs in Agent & Model. Errors and action-required notices appear above the editor with their recovery actions.

Fast uses a lightning icon and Ultrafast uses a rocket icon. The collapsed Agent & Model button places it after the Thinking label and identifies the speed in its accessible description. The expanded panel's Speed row places the same icon after the speed value. Standard speed has no icon.

The collapsed Agent & Model button shows the current Thinking level when known. The expanded Thinking row and picker heading mark a known inherited level as **High (default)**, for example. If there is no known level, the button omits it and the details show the Model’s configured summary, such as **Provider default**. Explicit selections carry no default marker. A stepped slider runs from a light tint of the a13n mark to its shadow color. The heading previews the level during dragging, and a reset action restores Default.

In saved chats, one compact row above the editor holds confirmed Coordinator or Worker identity and Activity shortcuts at the left and context/cost at the right. New Worker drafts show their removable assignment above the editor. Debug mode gives the expanded usage metrics and Run diagnostics their own trailing-aligned row. On narrow layouts, the diagnostics may wrap without moving controls off-screen. Bot keeps context/cost visible and shows the Activity controls in Debug mode; attachment and microphone controls stay in the composer. Sustained live connection status uses quiet, unboxed text, collapsing to an accessible connection icon when space is limited; activation opens details on keyboard and touch as well as pointer. Its appearance does not shift the composer or usage controls. Narrow rows consolidate Activity shortcuts into their existing menu before crowding status and usage. Context shows a compact token count preceded by a brand-purple occupancy ring, or the context icon when occupancy is unknown; cost retains `$`; cache rate appears inside the popovers. When an ACP chat has a cache rate but no occupancy, the Context control uses the context icon and an unavailable occupancy value. Units and unavailable values follow the conversation contract.

Usage popovers lead with the requested figure and unit, then aligned supporting rows. Chat usage keeps token and cost totals in the overview and shows cache rate in the aligned token breakdown rows. Breakdowns expand inside one bounded reader; help carries accounting explanations. Avoid a card, subtitle or large gap for every metric. Scope changes preserve position and alignment.

Input predictions replace the empty composer placeholder with quiet, upright ghost text matching the placeholder tone. The full suggestion wraps within the editor, preserves line breaks, and uses the editor's vertical scrolling when it exceeds the available height. Directly beneath the text on the same leading axis sits a compact accept button (labeled `Tab` on fine pointers and **Use suggestion** on coarse pointers) paired with a quiet dismiss button, using shared button targets on touch without overlaying the preview. Preview appearance follows reduced-motion preferences and shows no loading indicator.

### Reader Edges

Content fades continuously toward the header and composer. No hard seam, ghosted text, text-shadow halo or blurred strip crosses a readable line. Apply the effect at the reading boundary; keep controls crisp and content fully readable away from it. Prose, tables and code retain their geometry through scrolling.

Chat headers use the same compact height without a bottom divider in single-column and split layouts. Saved ordinary empty chats have no central instructional hero; the New draft retains its entry heading and Project selector. Coordinator introductions follow their behavior contract.

The chat header's **Activity** button keeps its quiet running count and adds compact worktree and link icons with counts when the open owner chat has references, keeping the sidebar free of worktree or link indicators. Inside the **Activity** floating card and supporting tabs, **Worktrees** and **Links** follow **Tasks** and **Notes** in the same section pattern; each row leads with the resource name, keeps branch or artifact status secondary, keeps open actions beside its worktree, and keeps the unlink affordance quiet.

## Background Work

The floating card sits 8px below the chat header and clears the chat page padding and transcript scrollbar gutter (48px from the chat area's right edge; 36px on narrow layouts). It is about 320px wide on desktop, using the elevated surface, overlay shadow and 16px radius. Subagents and Tool calls each show at most three single-line rows and a quiet View all action. Names ellipsize with full names and previews in tooltips. A 16px character/icon, text start, compact state/duration and reserved Stop slot share axes. Commands use the shared code size; metadata uses secondary text and tabular figures. Touch rows retain 44px targets. Use one flat hover fill.

The Subagents and Tool calls history tabs reuse those rows with scrolling and Show more; the tab header names the section, so rows start without a section heading. Item tabs reuse the resource strip's truncation and close controls. Child tabs have no composer; their Stop action sits beside state in the header, matching tool tabs. Accepted Stop shows the shared loading indicator in the same slot until terminal state arrives. Saved/live readers reuse transcript components and checkpoint cut-over; notices remain quiet execution links. Tasks and Notes remain the composer's only work shortcuts.

Child identity is a small generated SVG glyph: a candy-colored rounded polygon with legible eyes. The Thread ID seeds its palette entry, shape, rotation, corner rounding, eye style, gaze and tilt. State uses text or gentle reduced-motion-aware motion, never identity hue. The shared identity role owns the palette and contrast rules. Empty, loading, error and narrow states preserve alignment.

## Settings, Dialogs and Popovers

- Settings groups use 16px horizontal insets. Headings sit 8px above their content. Desktop rows have 8px vertical insets and a 48px minimum; controls center against the complete label/description block. Nested disclosures reuse the group's surface and inset.
- Form dialogs use the geometry above. Dialog titles and descriptions scale with interface text; popover titles use the smaller UI-label size at weight 500. Narrow dialogs reduce horizontal gutters while retaining the shared close placement and vertical spacing. Text entry uses available width; short selectors may sit beside labels. Wider complex editors and readers need actual content to justify the width. Advanced sections and folder browsers scroll within a bounded body; actions stay reachable and own the footer inset once.
- Narrow forms stack where needed, fit the visible viewport and accommodate the software keyboard. Long values stay inspectable.
- Menus use one 4px outer inset, aligned icon/text columns and trailing states. Separate functional groups only. Small menus need no page-style title or close button; nested choices retain one Back header. Optional explanations use help; consequences stay visible.
- Popups fit the viewport independently of trigger width. Opening a dialog hides its originating menu through entry and exit; closing restores focus without reopening the menu. Form footers pair Cancel and the primary action; information-only dialogs use Close.
- Tabs retain recognizable selected, hover and focus states with aligned content edges. Reuse the accepted treatment for each role; do not interchange navigation tabs and mode selectors.

## Connectors

Every Connector follows the same account-first presentation in Settings and conversation setup. Use the backend's optional brand and logo hints through the shared brand renderer; keep the mark adjacent to the service or account name in the chooser, account list, setup header and chat offer. Missing, unknown or failed images use a generic mark. Do not introduce provider-specific page components or infer branding from action IDs.

Account rows lead with the account name, then service name and a compact textual status. Keep one Add connection action. The account menu uses aligned semantic icons with visible labels. Supporting service descriptions belong in the chooser; avoid repeating them on every saved account.

Setup has one primary action with a visible label. Known `edit` and `test` submit actions may use secondary icon-only buttons with translated tooltips and matching accessible names when they are not primary. Confirmation actions and unknown icon tokens retain visible labels. Open-URL and copy controls keep their descriptive labels beside their glyphs. The Host maps semantic tokens uniformly; a plugin supplies no CSS, arbitrary SVG markup, glyph-library names or icon-only override.

Keep names, field labels, permissions, saved-versus-tested distinctions, destructive consequences, conflicts and recovery visible. Remove repeated instructions before shrinking text or replacing meaningful status with color alone. Icon-only targets retain focus and touch geometry under the shared accessibility rules. Presentation changes never dispatch actions or alter setup ordering and confirmation.

## Copy and States

Use concise action labels, including **New**, **Search** and **Goal**. Remove repeated context and optional technical explanations from the resting view; keep consequential permission, deletion, conflict and retry information beside its action. Thinking and Speed reflect actual Model capabilities and distinguish inherited defaults from explicit values.

[Feedback Placement](04-workbench-interaction.md#feedback-placement) gives each failure one recovery owner. Do not repeat the same error in the header, transcript, composer and footer. Preserve drafts and expose the relevant next action.

Loading, empty, error, disabled and expanded states retain alignment. Refreshes and directory navigation retain existing content without flashing. Empty states align to their owning column. Long names and expanded readers keep actions reachable; compactness never removes recorded information or accessibility.

## Implementation Owners

- [Harness theme](../../../frontend/apps/a13n-harness-ui/src/shell/theme.css): tokens, typography, control and overlay treatment.
- [Settings compositions](../../../frontend/apps/a13n-harness-ui/src/shell/settings.tsx): grouped forms and label/value rows.
- [Shared UI and brand](../../../frontend/packages/a13n-ui/README.md): primitives, focus, overlays and identity assets.
- [Review fixtures](../../../dev/harness-ui/review.py): representative conversation and recovery content.

Fix recurring issues at their owner and keep fixtures representative when affected behavior changes.

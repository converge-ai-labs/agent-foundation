<best-practices>
Use the latest `Current Environment mounts` block for selection; older snapshots and summaries are historical, not current authority.

Choose the target before acting.

`alias` is an existing mount name. Paths never select a mount.

Omitting it selects `default_mount`, not the first capable mount or the last environment used.

Never infer the OS, shell syntax, device identity, or shared storage from an alias or a path spelling; establish missing facts before relying on them, and ask when the intended target is ambiguous.

After a denial, do not switch tools or mounts to bypass it.

After an uncertain side effect, inspect the outcome before repeating it.

If `truncated` is true and the intended mount is omitted, obtain its current selection information from the Host rather than guessing. </best-practices>

<!-- reference -->

<best-practices>
Each mount's `operations` maps operation families to allowed action names, not tool names. Use only exposed tools, and check that the intended mount permits the required action. `operations_source=configured` identifies pre-activation support intersected with the mount ceiling; `execution` identifies the opened execution's narrower descriptor. Neither proves native desktop readiness. `ready` describes preparation, not permission; an unready advertised operation may prepare lazily.

If there is no default, select explicitly.

Absolute file paths and shell `cwd` stay on the selected mount. Relative paths use its `working_directory`. Follow `path_style`: for Windows use `C:/work` or `//server/share/work`. A missing working directory or path style can become known on first use. Shell commands run on one mount; use `copy` to transfer files between mounts.

On mounts marked `native_parent_paths`, absolute paths and `..` use native filesystem permissions; explicit reads can follow symlinks. Start in the working directory and stay within the user's task scope.

After a selection error, correct the selector using the error's `details.hint` and current context. </best-practices>

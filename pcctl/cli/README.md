# CLI

Parse the user's command line, dispatch to the appropriate local program or send a daemon request, and
render the response to stdout and stderr. The launcher selects this package except for the hook hot path.

- `parser`: command and argument definitions in their historical order.
- `help_text`: exact help text and examples.
- `command`: command selection, exit status and lazy imports.
- `common`: coordinate arguments, lexical absolute paths, response decoding and command errors.
- `requests`: client-backed commands.
- `recording`: recording subcommands and file output.
- `__init__`: compatibility entry points.

The client reads the daemon socket using the existing JSON protocol. No service is contacted while
constructing the parser. Runtime paths come from the configuration snapshot. User-supplied absolute paths
are normalized lexically, not resolved through symbolic links, to retain the daemon request contract.
The CLI retains the exact written frame path spelling in its textual output. The daemon result is dynamically
typed at the JSON boundary; the entry points are imported only for the selected command.

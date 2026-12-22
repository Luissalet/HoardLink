# toolbox: which tool does this

`hoard_link/hub/toolbox.py` (the facet), `agent_call.py` (what `hub_call_app` adds to a call), `app_catalogue.py` (`hub_app_tools`),
`materials_tools.py` (the materials as an agent reads them).

The apps have thousands of tools between them, and reading their catalogues costs an agent more than the errand itself. These tools answer
in the size of the question.

## Finding a tool

`hub_tool_find {q, app?, limit?, lang?}` takes a plain sentence in Spanish or English and answers the few tools that fit, best first:

    {"app": "boltagon", "tool": "reading_cast_suggest", "does": "…", "args": "text, language?, …", "convert": "text → audio", "writes": true}

- `args`: the names of the arguments, the required ones first;
- `convert`: the tool is also a way of the materials, so `hub_convert` does it without knowing its arguments;
- `stopped`: apps in the answer that are not running. `hub_call_app` starts them.
- `only_declared`: apps whose catalogue was never read. Only what their manifest declares is known until they start once.

Catalogues are kept in `<data>/toolbox/<app>.json` each time the Hub reads one, and a running app is read again after 15 minutes. Words are
compared by their stem, together with the idea behind them (`_IDEAS`: one line per idea, in both languages), and a tool that answers the whole
sentence goes before one that answers a word of it.

## The tools of one app

`hub_app_tools {app}` lists up to 80 as `name(arguments) · what it does`. `query` searches inside the app, `tool` or `tools` explain some of them
(each argument with its type and what it is for, `*` when required, shared types in `types`), `offset` goes on and `full: true` gives the JSON
schemas. With the app stopped it answers from the kept catalogue, and if there is none it starts the app. A worker with a declared scope gets
the same answers as before.

## A call that helps

`hub_call_app` adds to what the app answers:

- `started`: the app was stopped, it was started and the call was made. `code: "app_starting"` when it takes more than a minute;
- `expects`: the arguments of the tool, when the app refused the ones it got; `similar`: names that do exist; `fix`: how to switch a module on;
- `things`: the addresses of what a write made or changed, when the app only gave an id;
- pictures written as base64 travel as MCP images, up to four.

`hub_start_app` waits a minute at most and then answers `state: "starting"`.

## Materials for an agent

`hub_things`, `hub_routes`, `hub_convert`, `hub_convert_status` and `hub_lineage` answer in one language (`lang`, the Hub's by default) and
without empty fields; `full: true` gives what the page gets. An address whose kind was guessed (`hoard://writer/chapter/…`) is put right, or
the answer names the kinds of that app. When no way is declared, `hub_routes` says what the thing can become (`can_become`) and which tools come
close (`tools`). `hub_convert` takes several results in `to` (a list), or several things in `uris`: those after the first are added to its
result when the app has a way to, and otherwise each makes its own.

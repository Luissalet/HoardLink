# The app host

The Hub loads a hosted app when somebody uses it and takes it out of memory when nobody does. The repository of the app
does not change: `python -m app` or `node server/index.js` keeps starting it on its own, with the shared code it vendors, for whoever downloads it.

## What runs

- **The front** (`hoard_link/hub/host_front.py`): one small process (about 15 MB, standard library only) that listens on
  the port of every hosted app. The address, the web origin and the token file of each app stay the same.
- **One process per loaded app** (`host_worker.py`, or `host_worker.mjs` for a Node app), with the app's own interpreter and
  packages and its normal launch command. `package.hoard_link`, or `server/hoard-link.js` and `server/hoard-commons/`,
  resolve to the Hub's copy, so every hosted app runs the same version of the shared code, whatever its vendored copy says.

A sleeping app answers its health check (`"hosted": {"loaded": false}`) and its tool list from the front. Any other
request loads it, and the caller waits for the answer. When it has been unused for the idle time (10 minutes unless
changed) it is closed the way Ctrl+C closes it. It is never closed while it has an open request (a stream or a WebSocket
counts), says `busy` in its health answer, uses the processor, has child processes or has a connection open to another
program (a model that is answering, a download).

A request with `X-Hoard-Passive: 1` is a look, not use. The Hub sends it when it gathers agendas, catalogues or searches.
A sleeping app gets its last answer to the same look while its data folder, its code and the date are the same;
otherwise it loads, answers and goes back to sleep.

## Why one process per app

Measured with five apps (atlas, dantzig, drucker, maxwell, shannon) on Linux:

| | loaded | unused | a crash |
|---|---|---|---|
| a process each, always on | 270 MB | 270 MB | ends one app |
| threads of one process | 182 MB | 182 MB (Python cannot unload numpy or ortools) | ends all five |
| a process each, on demand | 290 MB | 14 MB | ends one app, which comes back with the next request |

Threads also share `os.environ`, the working folder, `sys.argv` and the version of every package. The memory they save
while everything is loaded is less than what sleeping saves, so the apps do not share a process. There are no groups of
compatible dependencies to maintain: each app keeps its own environment.

## The manifest

`x-family.hosted` in `faustus-plugin.json`:

```json
"hosted": true
"hosted": {"sleep": false}
"hosted": {"idle_minutes": 30}
"hosted": {"ok": false, "why": {"es": "Abre su propia ventana.", "en": "It opens its own window."}}
```

`sleep: false` is for an app that works by itself (a clock, a queue, a watcher): it is loaded at once, stays loaded and is
loaded again if it falls. Without the key the app runs as always. `x-family.isolated_instance` is needed to check it.

An app can be hosted when its launch command is Python (`-m package` or a script) or Node (a script), it serves one loopback
port and it reads its port from that command. Lending the shared code to a Node app needs Node 22.15 or later; with an older
one the app uses the copy it vendors. To be put to sleep it must keep everything it needs on disk and report work that
outlives a request as `busy: true` (or `{"working": true}`) in its health answer. An app that always says `true` or
`false` is taken at its word; for the rest the front looks at the process itself, as above.

## If something fails

A load that fails is tried again with the library the app vendors, and then the app is started exactly as on its own, on
its port; the request that woke it is answered in the end. The same steps follow three crashes in ten minutes. The step
that worked is remembered until the code of the app changes. If the front ends, the loaded apps keep running and join the
next one; the Hub starts it again within seconds.

## Hub

- State `running` with `asleep: true` in `/api/apps` for an app at rest, and `hosted` with its state, memory and use.
- `GET /api/app-host`, `POST /api/app-host` `{enabled?, idle_minutes?, app?, hosted?, action?: "load" | "sleep"}`; tools
  `hub_app_host` and `hub_app_host_set`; the tab «Memoria de las apps» in Sistema.
- Settings in `<data>/app-host.json`. `HOARD_HUB_APP_HOST=0` turns hosting off for one run of the Hub.
- Stopping an app closes its port. The front keeps every other port, so the Hub refuses to stop its process.

## Checking a machine

```
python scripts/check_app_host.py --enable
```

runs every hosted app twice on free ports with empty data of its own, on its own and under the host, compares what its
page, routes and read-only tools answer, puts it to sleep, wakes it with eight requests at once and kills its process.
`--enable` turns hosting on for the ones that pass and leaves the others on their own process.

# Modes and summaries: routes, tools and what an app can say

Behaviour: [modes](../facets/modes.md), [summaries](../facets/summaries.md). Reading needs the page's session or a family
token; changing something, the page or the Hub's token. Texts come as `{es, en}`.

## Modes

`GET /api/modes` → `{active, mode, home, since, by, until, applying, did, last, modes, topics, apps, groups, spheres}`.

- `home`: `{blocks, focus, apps, types, projects}`. `blocks` are the front page's blocks (`attention`, `summary`, `resume`,
  `projects`, `apps`, `memory`, `freshness`, `activity`, `status`, `things`, `suggestion`, `night`, `time`); a page ignores the
  ones it does not know. `apps`, `types` (the kinds of the materials contract) and `projects` say which things it shows. An
  empty list is everything.
- `by`: `person`, `agent`, `hours`, `app` or `app:<id>`. `did`: what leaving will undo. `last.stay[].why`: `window`, `working`,
  `gpu`, `calls`, `keep_alive`, `service`, `cannot_come_back`, `unknown`.

| Route | Body | |
|---|---|---|
| `POST /api/modes/set` | `{id, wait?}` | enter by id or name; `todo` leaves |
| `GET /api/modes/plan?id=` | | what it would start, wake, put to sleep and leave alone |
| `POST /api/modes/save` | `{mode}` | create or change; keys left out keep their value |
| `POST /api/modes/remove` | `{id}` | |
| `POST /api/modes/restore` | | the Hub's own modes as they came |

A mode: `{id, name, home, apps: {prepare, open, groups, sleep, keep}, models: {services: [{id, gpu}], ollama, free}, interrupt: {who,
apps, topics, urgent}, sphere, enter: {hours: [{start, end, days}], apps, leave_with_app}}`.

Events: `hub.mode.changed {from, to, by}`, `hub.mode.applied {mode, started, slept, …}`, `hub.mode.saved {mode}`.
Tools: `hub_mode_set {mode, wait?, dry_run?}`, `hub_mode_get`, `hub_mode_list`, `hub_mode_save {mode | remove}`.
In the page: `window.HubModes` (`active()`, `list()`, `set(id)`, `shows(block)`, `openEditor(id?)`) and the window event `hub:mode`.
`window.HubPaletteSources` is a list of functions that return commands for Ctrl K; the modes are there.

## Summaries

`GET /api/summary?sphere=` → `{since, until, last_sent, counts, sections: [{id, name, lines}], hours}`. Sections in order: `due`,
`waiting`, `parcels`, `buys`, `money`, `work`, `news`, `other`, `system`. A line: `{id, ids, app, app_name, kind, kind_name, topic,
title, detail, ts, count, expires, url, action, told, opened, snoozed, new}`; a folded one has `folded`, `children` and a
`{es, en}` title.

| Route | Body | |
|---|---|---|
| `GET /api/summary/last?sphere=` | | `{digest: {part, date, ts, title, markdown, sent} \| null, interrupting: {count, lines}}`: the last one sent, and what interrupted since yesterday and still matters |
| `POST /api/summary/act` | `{ids, action, until?}` | `open` (returns `url`), `done`, `dismiss`, `snooze`, `mute`, `undo`; send the line's `ids` |
| `POST /api/summary/hours` | `{sphere, morning?, evening?, enabled?}` | an empty evening removes it |
| `GET /api/summary/rules` | | the ordered rules with their sentence, what was learned, types and topics |
| `POST /api/summary/rules` | `{rule, before?}`, `{remove}`, `{forget}` or `{reset: true}` | |
| `GET /api/summary/replay?days=7&sample=0` | | what the last days would have been with the current rules; changes nothing |
| `GET /api/summary/explain?id=` | | why a notice interrupted, waited or was archived |
| `GET /n/<id>` | | goes to the notice's place and notes that it was opened |

A rule: `{id, name, when: {topic, app, kind, words, priority, expires_within_h, action, in_use, repeats}, then: now | summary | silent,
enabled}`. Event: `hub.summary.changed`. Tools: `hub_summary`, `hub_summary_act`, `hub_summary_rules`, `hub_summary_replay`; composing or
sending the text is `hub_today_digest {sphere?, part?: morning | evening, send?}`.

## For an app that notifies

`POST /api/notify` (and `fam_notify.notify`, `family.notify`) also take:

- `expires`: when it stops being useful, epoch or ISO. **This is what makes a notice interrupt.**
- `action`: what to do about it, a short verb.
- `thing`: what it is about; its next state replaces this one in the summary.
- `topic`: one of `notice_rules.TOPICS`, when the group does not say it.

Without them the Hub infers all four from the text, `group` and `dedupe_key`. The answer carries `lane` and `why`, and `held` can
also be `mode` or `silent`.

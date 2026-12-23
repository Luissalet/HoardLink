# Language (facet `language`)

One language for the whole Hub. ES/EN in the top bar, keeps it in `<data>/hub.json` (`language`), so it
holds for the window, for any browser and for the phone; a page that was open takes it on coming back to it (event `hub.language`).

With nothing chosen (`auto`) it is the one of the computer: the environment, or the first of the languages in the settings of
Windows. When the computer does not say, each browser uses its own.

- `GET /api/language`: `{language: "es" | "en" | null, chosen, choice}`
- `POST /api/language` `{language: "es" | "en" | "auto"}`
- Agents: `hub_language`

Every page starts with `/ui/browser-session.js`. The server puts the language before it, so a page is drawn in it from the first
letter; the scripts go on reading `localStorage["hub.lang"]`.

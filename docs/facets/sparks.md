# The Sparks, one by one (facet `sparks`)

Home and System → Status have a **Sparks** card under the GPUs: a line for each Spark with whether it is on, which of Faustus,
Hermes and Prometheus it carries, the model or the workshop it is for, the memory in use, the temperature, the processor and the GPU. In the workshop it also says
which pieces its jobs are on, or for how long nobody has sent one. A line opens [the workshop](workshop.md), where they are changed. Without Sparks there is no card.

| Who says it | What | When |
|---|---|---|
| Prometheus (`workshop_status`) | Everything it measures | While it answers |
| The relay's post of each Spark (port 5297, read only) | That its machine is on, and which Spark is in charge of Faustus and Hermes | Always |
| SSH, one short question to each | Temperature, GPU and memory | Only while Prometheus does not answer |

The page never waits for them: it shows the last picture (`snapshot.sparks`), read again behind it after ten seconds, or thirty
when it is asked over SSH, and only while somebody looks. A Spark is said to be off when none of the three has seen it on. A
picture older than two minutes is not shown as if it were now.

## When another Spark goes on

If the Spark of Faustus goes off, another one goes on with Faustus and Hermes (Prometheus, `docs/RELAY.md`). The Hub asks the
posts who is in charge and looks for the two apps **there**: `where`, state and address are the ones of that Spark in the Faustus
card, the bar, the list of apps and `hub_placement_status` (`remote.relay`). While their own Spark is on again but has not taken
them back, it passes on what arrives, so the usual addresses are kept. While it is off, the address is the one of the Spark that
went on; if that one has none, the card says that there is nothing to open from here. Prometheus stays with its own Spark.

`GET /api/sparks`; tool `hub_sparks_status` (also says who is in charge). Code: `hoard_link/hub/sparks.py`,
`placement.py` (`_with_relay`), `ui/status.js` (`sparksTile`). Tests: `tests/hub/test_sparks.py`.

# The reviewer's note

When a delivery reaches the board, the Hub asks the family's reviewer how likely it is that the review asks for changes. The reviewer is a small predictor that Pygmalion's Hoard learned from past reviews (`reviews_predict`; how it is made and measured is in Pygmalion's `docs/REVIEWS.md`). If it flags the delivery, one line goes to the task's thread, written by `revisor` as a `system` message:

> Probable cambio, 58 % (lo habitual es 28 %): cambia código y no toca pruebas; ya volvió con cambios antes. Nota automática del revisor, no es un veredicto.

- **It is a note.** The delivery is stored and announced first and nobody waits for the answer. No state, verdict, mention or permission depends on it.
- **One line, once.** An answer that arrives after the review, or after another delivery of the same task, is dropped. Deliveries that are not flagged get nothing.
- **It does not wake anything.** The Hub asks only while Pygmalion is listening. Questions go one at a time through a queue (`agora_forecast.py`), so a burst of deliveries is a wait, not a load.
- **The switch** is in Pygmalion: `reviews_serve` with `enabled=false`, or the Reviewer screen. With no system chosen it says nothing.

Each note emits `agora.task.forecast` with `task_id`, `submission_revision` and `probability`.

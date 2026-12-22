# Blender (`blender`)

Blender as one more place of the family. Module `hoard_link/hub/blender.py`, page `/blender`, and an add-on for Blender itself in
`hoard_link/hub/blender_addon/hoard_mesa` (Blender 3.6 and later). The Hub installs the add-on with one button in every Blender of the
computer; it opens as the tab **Mesa** of the side panel (N) of the 3D view.

## What the panel does

* **Your things**: the tray and the recent things that serve in Blender (parts, voxels, terrain, pictures, colours, characters), with their
  thumbnail and a search. One click brings a thing in at its real size, in its own collection, with its materials; it can also be placed with
  the mouse.
* **In this scene**: what came from an app, its version, whether it has been edited here and whether there is a newer version there. *Update*
  puts the new version in the same place and keeps its position, modifiers and groups. *Return* takes the edited piece back: as a new version
  when the app takes meshes into that kind of thing, or as a proposal with before and after when it has changed there meanwhile.
* **Take to**: the routes the Hub knows for what is selected (print, colour, render, whatever each app declares), or the tray.
* **Print check**: thin walls, overhangs, open borders and loose bodies painted over the part, with their measure in mm.
* **Faustus**: what is asked there is done in a **branch**, a copy in a Blender apart, without a window. The person sees each change in place
  and keeps or discards them one by one; Ctrl+Z undoes the decision.
* **Scale**: which unit of the scene is a millimetre. *Automatic* reads the units of the scene.

Nothing listens inside Blender and nothing waits for the network in its window: the add-on asks the Hub from threads, and what takes long
(formats, checks of large parts, branches) runs in a second Blender without a window. Without the Hub the panel shows the last list it
had, asks the apps that are open directly and keeps what was sent until the Hub is back.

Edits made with the Hub open reach an open Blender by themselves: the add-on updates in place.

## Where each piece keeps its origin

The collection of a piece carries `hoard_uri`, `hoard_revision`, `hoard_title` and `hoard_app`; its objects carry the signature they had when
they came in, which is how the panel knows they were edited. They are saved in the `.blend`.

## Routes

| Route | Does |
|---|---|
| `GET /api/blender` | versions installed, state of the add-on in each, windows open now with their pieces and branches, last returns |
| `POST /api/blender/install`, `/uninstall` `{versions?}` | through each Blender's own installer, without a window |
| `GET /api/blender/addon.zip` | the add-on, to install it by hand |
| `POST /api/blender/bring` `{uri \| uris \| path, session?}` | puts things in the open Blender, or opens it with them |
| `POST /api/blender/run` `{code, branch?, session?}` | Python in a branch or, without one, in the open scene in one undo step |
| `POST /api/blender/look`, `/check`, `/do` | a picture, the print check, any other order of the add-on |
| `POST /api/blender/ask`, `/stop` | what the person asks for in the panel |
| `POST /api/blender/return` | a piece goes back to its app |
| `POST /api/blender/pulse`, `/answer` | the add-on's own long question and its answers |

## Tools

`hub_blender`, `hub_blender_install`, `hub_blender_bring`, `hub_blender_scene`, `hub_blender_branch`, `hub_blender_run`, `hub_blender_look`,
`hub_blender_branch_ready`, `hub_blender_decide`, `hub_blender_check`, `hub_blender_return`, `hub_blender_update_piece`.

Blender is a **guest** of the materials facet (`Facet.guest`): it takes meshes, pictures, colours and characters without being an app, so
«Blender» appears among the destinations of Ctrl K and the tray in every app.

## Settings

`HOARD_BLENDER_PATHS` (list separated as in `PATH`) names the Blenders to use instead of looking for them; an isolated Hub sees only those.
`HOARD_BLENDER_DATA_DIR` is the folder of the add-on (cache, list, waiting returns).

## Tests

`tests/hub/test_blender.py` talks with a simulated window. `tests/hub/test_blender_program.py` runs inside each Blender it finds: formats in and
out at their size, a newer version in place, a branch, the check and the way back.

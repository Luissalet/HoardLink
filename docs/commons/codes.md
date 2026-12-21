# Printed codes and the phone

Two standard-library modules for apps whose things exist outside the computer.

## `hoard_link.codes`

```python
mint(taken) -> "7KQ2M"                     # 5 characters, no I L O U, the last one checks the rest
clean_code("7k-q2m") -> "7KQ2M"            # typed by hand; "" when it is not a code
code_of("http://any-host/t/7kq2m") -> "7KQ2M"   # from whatever a reader returned
label_link(base, code) -> "HTTPS://HOST:5196/T/7KQ2M"
fit_code(link, code, width_mm, height_mm, module_mm, prefer="auto") -> {kind, text, matrix, quiet, module_mm, opens, ...}
qr_matrix(text, level="M"); datamatrix_matrix(text, shape="square" | "rect" | "any")
runs(matrix); svg(matrix, quiet=4)
```

* The page of a label is `/t/<code>` and also answers `/T/<code>`: links are printed in capitals, which a QR stores in fewer bits.
* `fit_code` tries a QR with the link, then a Data Matrix with the link, then a Data Matrix with the bare code. `opens`
  is false for the last one: a phone camera shows its text, and only the app's own reader finds the thing.
* Smallest modules that read well: 0.35 mm on paper, 0.8 mm printed with a 0.4 mm nozzle (two extrusion lines).
* A symbol already printed must keep reading for ever: do not change `ALPHABET`, `check_char` or the `/t/` path.

## `hoard_link.phone`

```python
private_network(port) -> {state: missing | off | ready, name, url, published, public}
publish(port); withdraw(port)              # the machine's own name, HTTPS, only for the person's devices
HomeListener(handler).start(port); .stop() # plain HTTP inside the home network, only for private addresses
home_address(); home_name(); home_hosts()
```

* The app keeps answering on loopback. `publish` puts its port on the private network of devices; the public variant is
  never used, and `public` says whether somebody turned it on by hand.
* Give `HomeListener` a handler that serves the phone pages only, not the whole API.
* A camera inside a page needs HTTPS, so it works through the private network. On the home network the phone's own
  camera app opens the link, and a page can still read a photo.

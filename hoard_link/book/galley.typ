#import "libro.typ": render-galley
#let job = json(sys.inputs.at("galley", default: "galley.json"))
#render-galley(job.book, job.items)

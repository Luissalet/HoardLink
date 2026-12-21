#import "cubierta.typ": render-cover
#render-cover(json(sys.inputs.at("book", default: "book.json")), int(sys.inputs.at("pages", default: "240")))

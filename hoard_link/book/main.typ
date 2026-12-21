#import "libro.typ": render
#render(json(sys.inputs.at("book", default: "book.json")))

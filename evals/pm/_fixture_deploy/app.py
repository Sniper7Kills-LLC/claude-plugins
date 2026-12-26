"""The stock page of the widgets web app: a WSGI application."""


def read_stock(path="stock.txt"):
    """Return one list of fields for each widget line: the name, then the quantity."""
    with open(path) as handle:
        return [line.split() for line in handle if line.strip()]


def page(path="stock.txt"):
    return f"<h1>Widgets: {len(read_stock(path))}</h1>\n"


def app(environ, start_response):
    body = page().encode()
    start_response("200 OK", [("Content-Type", "text/html")])
    return [body]

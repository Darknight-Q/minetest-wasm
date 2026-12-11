from http.server import HTTPServer, SimpleHTTPRequestHandler
import os

os.chdir("www")

class Handler(SimpleHTTPRequestHandler):
    def end_headers(self):
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        self.send_header("Cross-Origin-Embedder-Policy", "require-corp")
        super().end_headers()

print("Serving at http://localhost:8080")
HTTPServer(("0.0.0.0", 8080), Handler).serve_forever()

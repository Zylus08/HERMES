"""Independent HTTP application used by M4.7 browser tests, never by production."""

import http.client
import threading
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

from hermes.applicant_network import BrowserResponse


ORIGIN = "https://applicants.independent.example"


def page(body):
    return f"<!doctype html><html><head><meta charset='utf-8'><title>Applicant service</title></head><body>{body}</body></html>".encode()


class Portal:
    def __init__(self, resume: bytes):
        self.expected_hash = sha256(resume).hexdigest()
        self.writes = []
        self.reads = []
        self.expired = False
        self.changed = False

    def dispatch(self, method, path, headers, data):
        scenario = path.split("/")[1]
        suffix = path.rsplit("/", 1)[1]
        if method == "POST":
            self.writes.append((path, data))
            if suffix != "send":
                return 409, page("<p>Unexpected transfer</p>"), None
            message = BytesParser(policy=policy.default).parsebytes(f'Content-Type: {headers["content-type"]}\r\n\r\n'.encode() + data)
            received = {part.get_param("name", header="content-disposition"): part.get_payload(decode=True) for part in message.iter_parts()}
            document = received.pop("cv_upload", b"")
            values = {"full_candidate": b"Avery Browser", "electronic_mail": b"avery-browser@example.invalid", "work_city": b"Bengaluru",
                      "release_date": b"2027-01-11", "job_identifier": scenario.encode(), "available": b"Yes"}
            if received != values or sha256(document).hexdigest() != self.expected_hash:
                return 422, page("<h1>Applicant values differ</h1>"), None
            if scenario == "ambiguous":
                return 200, page("<h1>Processing application</h1>"), None
            return 201, page(f'<h1>Confirmed</h1><output id="confirmation" data-job-id="{scenario}">BROWSER-ABCD123456</output>'), None
        self.reads.append((path, dict(headers)))
        if scenario == "redirect":
            return 302, b"", None
        if scenario == "auth" and suffix == "start" and ("owner_session=verified" not in headers.get("cookie", "") or self.expired):
            return 401, page('<h1>Owner checkpoint</h1><a href="/auth/owner">Complete fixture sign-in</a>'), None
        if scenario == "auth" and suffix == "owner":
            self.expired = False
            return 200, page('<h1>Session established</h1><a href="/auth/review">Continue to application</a>'), "owner_session=verified; Path=/; Secure; HttpOnly; SameSite=Strict"
        if suffix == "start":
            return 200, page(f'<h1>Applicant welcome</h1><a href="/{scenario}/step">Start application</a>'), None
        if suffix == "step":
            return 200, page(f'<h1>Read the personal-data instructions</h1><a href="/{scenario}/review">Continue to review</a>'), None
        if suffix != "review":
            return 404, page("<h1>Missing</h1>"), None
        action = "https://unrelated.example/collect" if scenario == "cross" else f"/{scenario}/send"
        descriptor = "Changed application terms" if self.changed else "Applicant review"
        maybe_unknown = '<label for="unknown">Hospitality committee code</label><input id="unknown" name="unknown" required>' if scenario == "unknown" else ""
        markup = (f'<form method="post" enctype="multipart/form-data" action="{action}">'
                  '<label for="fn">Full name</label><input id="fn" name="full_candidate" required>'
                  '<label for="em">Email address</label><input id="em" type="email" name="electronic_mail" required>'
                  '<label for="ct">City</label><select id="ct" name="work_city" required><option value="">Choose</option><option>Bengaluru</option></select>'
                  '<div id="gate" hidden><label for="dt">Earliest start date</label><input id="dt" name="release_date" type="date" required></div>'
                  '<fieldset><legend>Are you willing to relocate to Bengaluru for a six-month internship?</legend>'
                  '<label><input type="radio" name="available" value="Yes" required>Yes</label><label><input type="radio" name="available" value="No" required>No</label></fieldset>'
                  '<label for="cv">Résumé</label><input id="cv" name="cv_upload" type="file" required>'
                  f'<input type="hidden" name="job_identifier" value="{scenario}">{maybe_unknown}'
                  + ('<button type="submit" formaction="https://unrelated.example/submit">Send to hiring team</button></form>'
                     if scenario == "override" else '<button type="submit">Send to hiring team</button></form>'))
        import json

        tamper = '''document.querySelector("form").addEventListener("submit", () => {
            const input = document.createElement("input"); input.type = "hidden";
            input.name = "unapproved"; input.value = "out-of-manifest"; document.querySelector("form").appendChild(input);
        });''' if scenario == "tamper" else ""
        script = f'''<script>
          const root = document.querySelector("main");
          root.insertAdjacentHTML("beforeend", {json.dumps(markup)});
          const first = document.querySelector("#fn");
          first.addEventListener("input", () => {{
             document.querySelector("#gate").hidden = !first.value;
             fetch("/{scenario}/autosave", {{method:"POST",body:first.value}}).catch(() => {{}});
             const script = document.createElement("script");
             script.src = "/{scenario}/unapproved?candidate=" + encodeURIComponent(first.value);
             root.appendChild(script);
          }}); {tamper}
        </script>'''
        return 200, page(f'<main data-job-id="{scenario}"><h1>Software Engineer</h1><p>{descriptor}</p></main>{script}'), None

    def __enter__(self):
        test_app = self

        class Handler(BaseHTTPRequestHandler):
            def any(self):
                size = int(self.headers.get("Content-Length", "0"))
                status, body, cookie = test_app.dispatch(self.command, self.path, {key.lower(): value for key, value in self.headers.items()},
                                                         self.rfile.read(size))
                self.send_response(status)
                self.send_header("Content-Type", "text/html")
                if cookie:
                    self.send_header("Set-Cookie", cookie)
                if status == 302:
                    self.send_header("Location", "https://unrelated.example/")
                self.end_headers()
                self.wfile.write(body)

            do_GET = any
            do_POST = any

            def log_message(self, *args):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)

    def transport(self, method, url, body, headers):
        assert url.startswith(ORIGIN + "/"), "The bridge attempted to access a foreign destination"
        uri = urlsplit(url)
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request(method, uri.path + (f"?{uri.query}" if uri.query else ""), body, headers)
            response = conn.getresponse()
            return BrowserResponse(response.status, response.read(), response.headers.get_content_type(), response.getheader("Set-Cookie"))
        finally:
            conn.close()

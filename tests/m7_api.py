"""Independent loopback OAuth and Gmail API contract, with fictional mailboxes."""

import base64
import http.client
import json
import threading
from datetime import UTC, datetime
from email import policy
from email.parser import BytesParser
from hashlib import sha256
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


EMAIL = "candidate@example.org"
MILLISECONDS = str(int(datetime(2026, 12, 6, 12, tzinfo=UTC).timestamp() * 1000))


def message(identity, thread, subject, body, sender="team@jobs.example.org", attachments=()):
    domain = sender.split("@")[-1]
    headers = [{"name": key, "value": value} for key, value in {
        "Subject": subject, "From": sender, "To": EMAIL, "Authentication-Results": f"mx.google.com; dmarc=pass header.from={domain}"}.items()]
    if attachments:
        parts = [{"filename": name, "mimeType": media, "body": {"attachmentId": "private-id", "size": 123}} for name, media in attachments]
        parts.append({"mimeType": "text/plain", "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}})
        payload = {"mimeType": "multipart/mixed", "headers": headers, "parts": parts}
    else:
        payload = {"mimeType": "text/plain", "headers": headers, "body": {"data": base64.urlsafe_b64encode(body.encode()).decode()}}
    return {"id": identity, "threadId": thread, "internalDate": MILLISECONDS, "labelIds": ["INBOX"], "payload": payload}


class MailAPI:
    def __init__(self):
        self.messages = {}
        self.reads = []
        self.writes = []
        self.sent = {}
        self.drafts = []
        self.initial = []
        self.changes = []
        self.history_id = "100"
        self.history_expired = False
        self.rate_limit = False
        self.drop_response = False
        self.wrong_account = False
        self.challenge = ""
        self.scope = ""

    def browser(self, state, authorize, _):
        redirect = "http://127.0.0.1:55888/oauth/callback"
        url = urlsplit(authorize(redirect))
        assert url.hostname == "accounts.google.com"
        data = parse_qs(url.query)
        assert data["state"] == [state] and data["redirect_uri"] == [redirect]
        assert data["code_challenge_method"] == ["S256"] and data["access_type"] == ["offline"]
        self.challenge = data["code_challenge"][0]
        self.scope = data["scope"][0]
        return redirect, "local-authorization-code"

    def handle(self, method, path, headers, raw):
        parts = urlsplit(path)
        query = parse_qs(parts.query)
        host = headers["X-Test-Upstream"]
        route = parts.path
        self.reads.append((method, host, route, query))
        if host == "oauth2.googleapis.com":
            fields = parse_qs(raw.decode())
            if route == "/revoke":
                assert fields["token"] == ["local-refresh-secret"]
                return 200, {}, {}
            if fields["grant_type"] == ["authorization_code"]:
                verifier = fields["code_verifier"][0]
                assert base64.urlsafe_b64encode(sha256(verifier.encode()).digest()).decode().rstrip("=") == self.challenge
                assert fields["code"] == ["local-authorization-code"]
            else:
                assert fields["refresh_token"] == ["local-refresh-secret"]
            return 200, {}, {"access_token": "local-access-secret", "refresh_token": "local-refresh-secret", "token_type": "Bearer", "scope": self.scope, "expires_in": 3600}
        assert headers["Authorization"] == "Bearer local-access-secret"
        if host == "openidconnect.googleapis.com":
            return 200, {}, {"sub": "other-subject" if self.wrong_account else "fictional-owner-subject", "email": EMAIL, "email_verified": True}
        assert host == "gmail.googleapis.com" and route.startswith("/gmail/v1/users/me/")
        route = route.removeprefix("/gmail/v1/users/me/")
        if method == "POST":
            assert route in {"drafts", "messages/send"}
            data = json.loads(raw)
            email = base64.urlsafe_b64decode((data["message"] if route == "drafts" else data)["raw"])
            parsed = BytesParser(policy=policy.default).parsebytes(email)
            assert str(parsed["From"]) == EMAIL and str(parsed["To"]).endswith("@jobs.example.org")
            assert str(parsed["Message-ID"]).startswith("<hermes.")
            self.writes.append(route)
            if route == "drafts":
                assert "gmail.compose" in self.scope
                self.drafts.append(email)
                return 200, {}, {"id": "draft-one"}
            assert "gmail.send" in self.scope
            identifier = f"sent-{len(self.sent) + 1}"
            self.sent[identifier] = (str(parsed["Message-ID"])[1:-1], email)
            if self.drop_response:
                return None
            return 200, {}, {"id": identifier, "threadId": identifier}
        assert "gmail.readonly" in self.scope
        if route == "profile":
            return 200, {}, {"emailAddress": EMAIL, "historyId": self.history_id}
        if route == "messages":
            q = query.get("q", [""])[0]
            if q.startswith("in:sent rfc822msgid:"):
                return 200, {}, {"messages": [{"id": ident} for ident, (wire_id, _) in self.sent.items() if q.endswith(wire_id)]}
            assert "in:inbox" in q and "after:" in q
            start = int(query.get("pageToken", [0])[0])
            out = {"messages": [{"id": ident, "threadId": self.messages[ident]["threadId"]} for ident in self.initial[start:start + 2]]}
            if start + 2 < len(self.initial):
                out["nextPageToken"] = str(start + 2)
            return 200, {}, out
        if route == "history":
            if self.rate_limit:
                return 429, {"Retry-After": "85"}, {}
            if self.history_expired:
                self.history_expired = False
                return 404, {}, {}
            assert query["historyTypes"] == ["messageAdded"]
            start = int(query.get("pageToken", [0])[0])
            result = {"historyId": self.history_id, "history": [{"messagesAdded": [{"message": {"id": ident, "threadId": self.messages[ident]["threadId"]}}
                for ident in self.changes[start:start + 2]]}]}
            if start + 2 < len(self.changes):
                result["nextPageToken"] = str(start + 2)
            return 200, {}, result
        if route.startswith("threads/"):
            identity = route.split("/")[-1]
            return 200, {}, {"id": identity, "messages": [row for row in self.messages.values() if row["threadId"] == identity]}
        if route.startswith("messages/"):
            identity = route.split("/")[-1]
            if identity in self.sent:
                return 200, {}, {"id": identity, "raw": base64.urlsafe_b64encode(self.sent[identity][1]).decode(), "labelIds": ["SENT"]}
            row = self.messages.get(identity)
            if row and query.get("format") == ["metadata"]:
                row = {**row, "payload": {"headers": row["payload"]["headers"]}}
            return (200, {}, row) if row else (404, {}, {})
        raise AssertionError("Unexpected Gmail operation")

    def __enter__(self):
        app = self

        class Handler(BaseHTTPRequestHandler):
            def request(self):
                value = app.handle(self.command, self.path, self.headers, self.rfile.read(int(self.headers.get("Content-Length", "0"))))
                if value is None:
                    self.close_connection = True
                    return
                status, headers, result = value
                raw = json.dumps(result).encode()
                self.send_response(status)
                for key, data in headers.items():
                    self.send_header(key, data)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = request
            do_POST = request

            def log_message(self, *_):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        return self

    def __exit__(self, *_):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(3)

    def transport(self, method, url, headers, data):
        parsed = urlsplit(url)
        conn = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        try:
            conn.request(method, parsed.path + ("?" + parsed.query if parsed.query else ""), data, {**headers, "X-Test-Upstream": parsed.hostname})
            response = conn.getresponse()
            return response.status, {key.casefold(): value for key, value in response.getheaders()}, response.read()
        except OSError as exc:
            from hermes.security import RemoteUnavailable

            raise RemoteUnavailable("Independent Gmail service closed the connection") from exc
        finally:
            conn.close()

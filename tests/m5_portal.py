"""Independent Workday-style portal. The existing loopback listener supplies HTTP only."""

from email import policy
from email.parser import BytesParser
from hashlib import sha256

from m47_portal import Portal, page


FORM = '''<main data-job-id="complex"><h1>Systems engineer</h1><p>Returning applicant profile</p>
<form method="post" enctype="multipart/form-data" action="/complex/submit">
<input name="posting" value="complex" type="hidden">
<section data-application-step="resume-import"><fieldset><legend>Personal information</legend>
<label>Full name <input name="candidate" required></label><label>Résumé <input name="document" type="file" required></label>
<output id="parsed"></output></fieldset><button type="button" data-next disabled>Next</button></section>
<section data-application-step="personal" hidden><fieldset><legend>Address 1</legend>
<label>Street address <input name="street" required></label><label>Country <select aria-label="Country" name="country" required><option value="">Select</option><option value="US">United States</option></select></label>
<label>State <select aria-label="State" name="region" required><option value="">Select</option><option value="CA">California</option></select></label>
</fieldset><button type="button" data-next>Next</button></section>
<section data-application-step="experience" hidden>
<fieldset><legend>Employment 1</legend><label>Employer <input name="job1" required></label><label>Employment start date <input type="date" name="start1" required></label></fieldset>
<fieldset><legend>Employment 2</legend><label>Employer <input name="job2" required></label></fieldset>
<fieldset><legend>Education 1</legend><label>University <input name="school1" required></label>
<label>Degree <select aria-label="Degree" name="degree" required><option value="">Select</option><option value="BS">Bachelor of Science</option></select></label>
<label>GPA <input aria-describedby="scale" name="grade" type="number" step="0.01" required></label><p id="scale">4-point scale</p></fieldset>
<fieldset><legend>Education 2</legend><label>University <input name="school2" required></label></fieldset>
<fieldset><legend>Skills</legend><label>Technical skills <input name="skills" required></label></fieldset>
<fieldset><legend>Certification 1</legend><label>Credential name <input name="credential" required></label></fieldset>
<button type="button" data-next>Next</button></section>
<section data-application-step="screening" hidden><fieldset><legend>Screening</legend><label>City <input name="city" required></label>
<div id="condition" hidden><label>Earliest start date <input type="date" name="start" required></label></div></fieldset>
<div>CONTEXTUAL</div><fieldset><legend>Disclosures</legend><p>Voluntary questions are completed by the applicant when requested.</p>VOLUNTARY</fieldset>
<button type="button" data-next>Review application</button></section>
<section data-application-step="review" hidden><h2>Review applicant details</h2><button type="submit">Submit application</button></section>
</form></main><script>
const form=document.querySelector('form');
form.document.addEventListener('change', async event => {
  const data=await event.target.files[0].text();
  if(data.includes('Fixture professional CV')) {
    document.querySelector('#parsed').textContent='Résumé preview ready';
    document.querySelector('[data-next]').disabled=false;
  }
});
form.city.addEventListener('input', () => {document.querySelector('#condition').hidden=!form.city.value});
form.querySelectorAll('[data-next]').forEach(button => button.addEventListener('click', () => {
  const current=button.closest('[data-application-step]');
  if([...current.querySelectorAll('input,select')].some(field => !field.checkValidity())) return;
  fetch('/complex/autosave', {method:'POST', body:new FormData(form)}).catch(() => {});
  current.hidden=true;
  current.nextElementSibling.hidden=false;
}));
</script>'''


EXPECTED = {"posting": b"complex", "candidate": b"Taylor Example", "street": b"12 Example Way", "country": b"US", "region": b"CA",
            "job1": b"Example Systems", "start1": b"2022-07-09", "job2": b"Archive Lab", "school1": b"Example University", "degree": b"BS",
            "grade": b"3.72", "school2": b"Example College", "skills": b"Python, Rust", "credential": b"Example Certificate",
            "city": b"Oakland", "start": b"2027-01-11"}


class ComplexPortal(Portal):
    def __init__(self, resume, *, ambiguous=False, voluntary=False, contextual=False):
        super().__init__(resume)
        self.checkpoint = "account-creation"
        self.valid = False
        self.ambiguous = ambiguous
        self.voluntary = voluntary
        self.contextual = contextual

    def transport(self, method, url, body, headers):
        result = super().transport(method, url, body, headers)
        if self.ambiguous and method == "POST":
            raise OSError("Independent service connection closed after receiving the application")
        return result

    def dispatch(self, method, path, headers, data):
        if method == "POST":
            self.writes.append((path, data))
            if path != "/complex/submit" or headers.get("cookie") != "owner_session=workday-test":
                return 409, page("Unexpected transfer"), None
            message = BytesParser(policy=policy.default).parsebytes(f'Content-Type: {headers["content-type"]}\r\n\r\n'.encode() + data)
            pairs = [(part.get_param("name", header="content-disposition"), part.get_payload(decode=True)) for part in message.iter_parts()]
            received = dict(pairs)
            document = received.pop("document", b"")
            expected = {**EXPECTED, "relocation": b"Yes"} if self.contextual else EXPECTED
            self.valid = len(pairs) == len(received) + 1 and received == expected and sha256(document).hexdigest() == self.expected_hash
            if not self.valid:
                return 422, page("Different application"), None
            if self.ambiguous:
                return 200, page("Processing application"), None
            return 201, page('<output id="receipt" data-job-id="complex">COMPLEX-A12345678</output>'), None
        self.reads.append((path, dict(headers)))
        has_cookie = headers.get("cookie") == "owner_session=workday-test"
        if path == "/complex/start":
            if self.checkpoint:
                checkpoint = self.checkpoint
                return 401, page(f'<main data-owner-checkpoint="{checkpoint}"><h1>Continue through the owner checkpoint</h1></main>'), None
            link = '<a href="/complex/form">Apply</a>' if has_cookie else '<a href="/complex/owner">Sign in</a>'
            return 200, page('<h1>Systems engineer job description</h1><p>Maintain storage systems.</p>' + link), None
        if path == "/complex/owner":
            return 200, page('<h1>Existing profile</h1><a href="/complex/form">Continue to application</a>'), "owner_session=workday-test; Path=/; Secure; HttpOnly; SameSite=Strict"
        if path == "/complex/form" and has_cookie:
            voluntary = '<label>Veteran status <input name="declaration" required></label>' if self.voluntary else ""
            screening = '<label>Would you relocate to Bengaluru for a six-month internship?<input name="relocation" required></label>' if self.contextual else ""
            return 200, page(FORM.replace("VOLUNTARY", voluntary).replace("CONTEXTUAL", screening)), None
        return 404, page("Missing application"), None

"""Read three documented public ATS APIs without sending candidate data."""

from hermes.adapters import ADAPTERS
from hermes.models import Platform


POSTINGS = {
    Platform.GREENHOUSE: "https://job-boards.greenhouse.io/greenhouse/jobs/8214722",
    Platform.LEVER: "https://jobs.lever.co/safe/9510407e-70d3-44d6-83f3-feecf7bd729c",
    Platform.ASHBY: "https://jobs.ashbyhq.com/ashby/ae720f13-ad8b-4fdd-a8c3-5625bdc83a33",
}


def main() -> None:
    for platform, url in POSTINGS.items():
        job = ADAPTERS[platform].lookup(url)
        print(job.platform, job.availability, job.role, bool(job.description))


if __name__ == "__main__":
    main()

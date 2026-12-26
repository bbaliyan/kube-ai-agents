"""Checks pipelines/*.yml: the CI schema of GitLab, the inputs and the rules that every job must keep.

Why a program: the schema covers one YAML document at a time and knows nothing of the inputs. The lint API of GitLab
does, but it needs a server and a token. Usage: lint.py <SHA-256 of the schema>, with the schema on stdin.
"""

import hashlib
import json
import pathlib
import re
import sys

import jsonschema
import yaml

INPUT = re.compile(r"\$\[\[ inputs\.([a-z-]+) \]\]")
WITHOUT_IDENTITY = {"rebuild", "list", "resolve", "fill"}
# The runner of another step runs these too.
SHARED_TAGS = {"list": "rebuild", "approve": "start"}
SCRIPT = r"task-tools [a-z-]+|python3 -I -B approve/task-tools\.pyz resolve"
# A person downloads the result of this step.
RESULTS = {"fill": ("developer", "1 day")}
# Two runs of these at the same time could pass a limit or replace the work of each other.
RESOURCE_GROUPS = {"start": "start", "push": "push-$[[ inputs.task ]]", "clean-up": "clean-up", "fill": "fill"}
ROOT = pathlib.Path(__file__).parents[2] / "pipelines"


def load(path):
    header, body = yaml.safe_load_all(path.read_text())
    return header, body


def check_file(path, validator):
    header, body = load(path)
    inputs = header["spec"]["inputs"]
    used = set(INPUT.findall(yaml.safe_dump(body, width=10000)))
    for document in (header, body):
        for error in validator.iter_errors(document):
            yield f"{'/'.join(map(str, error.absolute_path))}: {error.message[:200]}"
    yield from (f"input {name} is not declared" for name in used - set(inputs))
    yield from (f"input {name} is not used" for name in set(inputs) - used)
    for name, spec in inputs.items():
        regex = spec.get("regex")
        # GitLab puts an input into the YAML as text, before it reads the YAML.
        if not regex and "options" not in spec:
            yield f"input {name} takes any text"
        if regex and not (regex.startswith("^") and regex.endswith("$")):
            yield f"the regex of {name} matches a part of a value"
        if regex and "default" in spec and not re.search(regex, spec["default"]):
            yield f"the default of {name} does not match its regex"


def check_jobs(body):
    jobs = {name: job for name, job in body.items() if isinstance(job, dict) and "script" in job}
    for name, job in jobs.items():
        variables = body[".task"]["variables"] | body[job["extends"]].get("variables", {}) | job.get("variables", {})
        if variables["GIT_STRATEGY"] != "none":
            yield f"{name}: it checks the project out"
        if not all(re.fullmatch(SCRIPT, line) for line in job["script"]):
            yield f"{name}: a script line is more than one step of the image"
        artifacts = job.get("artifacts")
        if artifacts and (artifacts["access"], artifacts["expire_in"]) != RESULTS.get(name, ("none", "1 hour")):
            yield f"{name}: a person can read its artifacts"
        if ("id_tokens" in job) == (name in WITHOUT_IDENTITY):
            yield f"{name}: it needs an ID token, or it must have none"
        if job.get("resource_group") != RESOURCE_GROUPS.get(name):
            yield f"{name}: it has another resource group"
        if name in SHARED_TAGS and job["tags"] != jobs[SHARED_TAGS[name]]["tags"]:
            yield f"{name}: it has another runner than {SHARED_TAGS[name]}"
    if set(RESOURCE_GROUPS) - set(jobs):
        yield "a job with a resource group is missing"
    if len({job["tags"][0] for job in jobs.values()}) != len(jobs) - len(SHARED_TAGS):
        yield "two jobs have the same runner tag"


def check_example(example, template):
    inputs = template["spec"]["inputs"]
    given = set(example["include"][0]["inputs"])
    yield from (f"input {name} does not exist" for name in given - set(inputs))
    yield from (f"input {name} is missing" for name, spec in inputs.items() if "default" not in spec and name not in given)


def check(directory, schema):
    validator = jsonschema.validators.validator_for(schema)(schema)
    for path in sorted(directory.glob("*.yml")):
        yield from (f"{path.name}: {problem}" for problem in check_file(path, validator))
    header, body = load(directory / "task.gitlab-ci.yml")
    yield from check_jobs(body)
    yield from check_example(load(directory / "example.gitlab-ci.yml")[1], header)


def main():
    data = sys.stdin.buffer.read()
    if hashlib.sha256(data).hexdigest() != sys.argv[1]:
        sys.exit("the schema has another checksum")
    if problems := list(check(ROOT, json.loads(data))):
        sys.exit("\n".join(problems))
    print("pipelines: ok")


if __name__ == "__main__":
    main()

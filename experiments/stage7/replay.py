"""Replay synthetic host reports and assess a hypothetical drain for new requests."""
import argparse
import csv
import json
from pathlib import Path
import sys

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))

from impact import assess, review_candidates
from scenarios import CASES, HOSTS, scenario


def report(case, hosts=(), caller=None, *, view=None):
    if view is None:
        view = scenario(case)
    inv = view.inventory
    default_host = {"second-drain": "C", "cache-drain": "K"}.get(case, "B")
    drain = sorted(set(hosts or (default_host,)))
    answers = []
    for service, operation in (("checkout", "place_order"), ("store", "buy")):
        for source in inv.rows(service):
            if caller and source.row.key.host != caller:
                continue
            answer = assess(view, source, operation, drain)
            answer["observed_only"] = review_candidates(view, source)
            answers.append(answer)
    return dict(case=case, scope=inv.scope, revision=inv.revision, time=inv.now, drain=drain,
                incomplete_hosts=inv.missing(), answers=answers)


def paths(result):
    if not result["dependencies"]:
        return result["state"]
    dep = result["dependencies"][0]
    labels = [c["identity"]["host"] + ("?" if c["state"] == "unknown" else "")
              for c in dep["candidates"] if c["state"] != "excluded"]
    return ", ".join(labels) or ("?" if dep["gaps"] else "none")


def lines(result, indent="  "):
    for dep in result["dependencies"]:
        target = dep["provider"] + "." + dep["interface"]
        kind = "required" if dep["required"] else "optional"
        yield f"{indent}{target} [{kind}] {dep['state']} | fallback: {dep['fallback']}"
        for c in dep["candidates"]:
            key = c["identity"]
            yield f"{indent}  {key['host']} ({key['instance']}) {c['state']} | {c['reason']}"
            if "downstream" in c:
                yield from lines(c["downstream"], indent + "    ")
        for gap in dep["gaps"]:
            yield f"{indent}  unknown | {gap}"


def fields(answer):
    prior = answer["before"]
    who = prior["caller"]
    return (who["host"], who["service"] + "." + prior["operation"], paths(prior),
            paths(answer["after"]), answer["impact"])


def render(data):
    print("Skifflet | Stage 7 | synthetic multi-host replay")
    print(f"{'/'.join(data['scope'])} | {data['case']} | revision {data['revision']} | t={data['time']}s")
    print("Proposed drain: " + ", ".join(data["drain"]) + " | new requests only")
    print("Primary dependency by caller    ? = uncertain candidate")
    layout = "{:<7} {:<23} {:<11} {:<11} {}"
    print(layout.format("Caller", "Operation", "Before", "After", "Impact"))
    for answer in data["answers"]:
        print(layout.format(*fields(answer)))
    for answer in data["answers"]:
        host, op, *_ = fields(answer)
        print(f"\n{host} | {op} | projected")
        print("\n".join(lines(answer["after"])) or answer["after"]["reason"])
        for edge in answer["observed_only"]:
            status = "stale" if edge["stale"] else "recent"
            print(f"  review only | {edge['provider']}.{edge['interface']} | {status}, age {edge['age']}s"
                  f" | trace coverage {edge['coverage']}")
    print("\nCapacity and fallback success are unverified. No routing or runtime action.")


def matrix(stream):
    writer = csv.writer(stream, lineterminator="\n")
    writer.writerow(("case", "drain", "caller", "operation", "before", "after", "impact"))
    for case in CASES:
        data = report(case)
        for answer in data["answers"]:
            writer.writerow((case, "+".join(data["drain"]), *fields(answer)))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, default="baseline")
    parser.add_argument("--drain", choices=sorted(HOSTS), action="append",
                        help="propose removing a host from new work, repeat for multiple hosts")
    parser.add_argument("--caller", choices=list("ADES"))
    output = parser.add_mutually_exclusive_group()
    output.add_argument("--json", action="store_true", help="include matching observations and policy contexts")
    output.add_argument("--matrix", action="store_true", help="write CSV for every standard scenario")
    args = parser.parse_args()
    if args.matrix:
        if args.caller or args.drain or args.case != "baseline":
            parser.error("--matrix takes no filters")
        return matrix(sys.stdout)
    data = report(args.case, args.drain, args.caller)
    if args.json:
        print(json.dumps(data, sort_keys=True, indent=2))
    else:
        render(data)


if __name__ == "__main__":
    main()

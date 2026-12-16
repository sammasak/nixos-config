"""acer's OTLP fragment as deployed, from the JSON the alloy-otlp gate builds from acer's config (ALLOY_OTLP), for the
alloy-otlp tests: `alloy run` with the instance's own run flags, its listener, storage and config pointed where a test
says (a test exports its own token). As a command: `config` prints the deployed fragment's path, `loki` the Loki
binary, `port` the OTLP receiver's port, and LISTEN STORAGE CONFIG prints the argv NUL-separated, for the shell test."""
import json
import os
import sys


def probe():
    with open(os.environ["ALLOY_OTLP"]) as f:
        return json.load(f)


def argv(listen, storage, config):
    p = probe()
    return [p["alloy"], "run", *p["runFlags"], f"--server.http.listen-addr={listen}", f"--storage.path={storage}",
            config]


if __name__ == "__main__":
    if sys.argv[1:] == ["config"]:
        print(probe()["config"])
    elif sys.argv[1:] == ["loki"]:
        print(probe()["loki"])
    elif sys.argv[1:] == ["port"]:
        print(probe()["otlpPort"])
    else:
        sys.stdout.write("".join(a + "\0" for a in argv(*sys.argv[1:4])))

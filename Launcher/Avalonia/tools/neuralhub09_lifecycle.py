#!/usr/bin/env python3
"""Combined lifecycle acceptance exercise; no live game or prefix arguments.

Deploy the full payload, create a launch preview, run the real disposable
Proton Cabinet probe while the game fixture exists, then restore game files.
This is not a game launch or production installer.
"""
from __future__ import annotations
import argparse
import configparser
import json
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from tools import neuralhub09_expanded_transaction as game
from tools import neuralhub09_launch_options as launch
from tools import neuralhub09_prefix_integration as prefix
from tools import neuralhub09_r30_preflight as check
from tools import neuralhub09_backend_transaction as backend
from tools.neuralhub09_cabinet_transaction import atomic_json


def progress(message):
    print(message,file=sys.stderr,flush=True)


def exercise(payload,bundle,proton,existing):
    progress("Validate expanded payload and Linux bundle")
    payload,hashes = game.verify(payload)
    bundle,count = launch.verify(bundle,proton)
    options = launch.generate(bundle,existing)
    results = {}
    prefix_result = None
    with tempfile.TemporaryDirectory(prefix="amdnr-lifecycle-") as work:
        root = Path(work)
        fixture = game.Fixture(root/"deployment",payload,hashes)
        before = fixture.snapshot()
        journal = root/"lifecycle.json"
        preview = root/"launch-options.txt"
        record = {"schema":1,"phase":"prepared"}
        atomic_json(journal,record)
        try:
            progress("Deploy full game fixture")
            fixture.install()
            for name,digest in hashes.items():
                check.checked(fixture.game,name,digest)
            if check.inspect(fixture.exe,fixture.game)["status"] != "baseline_preflight_passed":
                raise ValueError("Game preflight failed.")
            results["expanded_game_deployed"] = True
            if backend.values(backend.read(fixture.game/"OptiScaler.ini")) != backend.HOST:
                raise ValueError("Unexpected backend profile.")
            results["host_configuration_verified"] = True
            record["phase"] = "game_deployed"
            atomic_json(journal,record)
            progress("Prepare launch preview")
            preview.write_text(options,encoding="utf-8")
            results["launch_preview_verified"] = preview.read_text() == options
            progress("Exercise actual disposable Proton prefix compatibility")
            prefix_result = prefix.exercise(proton,bundle,fixture.game/check.PRIVATE/"neuralhub_host.dll")
            if not prefix_result["passed"]:
                raise ValueError("Combined prefix probe failed.")
            results["prefix_probe_and_restoration"] = True
            results["game_unchanged_during_prefix_probe"] = all(
                check.digest(fixture.game/name) == digest for name,digest in hashes.items())
            if not results["game_unchanged_during_prefix_probe"]:
                raise ValueError("Game changed during prefix probe.")
            record["phase"] = "validated"
            atomic_json(journal,record)
        finally:
            progress("Restore game fixture and remove launch preview")
            try:
                if (fixture.journal/"receipt.json").is_file():
                    fixture.rollback()
                    fixture.rollback()
            finally:
                preview.unlink(missing_ok=True)
            results["game_restored"] = fixture.snapshot() == before
            results["launch_preview_removed"] = not preview.exists()
            record["phase"] = "restored"
            atomic_json(journal,record)
        # Exercise outer lifecycle failure compensation without another
        # expensive Proton startup. The prefix module tests its own recovery.
        progress("Test compensation after simulated prefix-stage failure")
        failure = game.Fixture(root/"failure",payload,hashes)
        before_failure = failure.snapshot()
        try:
            failure.install()
            raise RuntimeError("simulated prefix-stage failure")
        except RuntimeError as error:
            if str(error) != "simulated prefix-stage failure":
                raise
            failure.rollback()
        results["prefix_failure_game_compensated"] = failure.snapshot() == before_failure
        progress("Reverify source payload and bundle after lifecycle")
        game.verify(payload)
        launch.verify(bundle,proton)
        results["source_integrity_preserved"] = True
    return {"passed":all(results.values()),"tests":results,
            "prefix_results":prefix_result,"payload_files_verified":len(hashes),
            "bundle_files_verified":count,"fixture_only":True,"steam_modified":False,
            "real_game_modified":False,"real_prefix_modified":False,
            "game_launch_tested":False,"install_ready":False,"rendering_verified":False}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--payload",type=Path,required=True)
    parser.add_argument("--linux-bundle",type=Path,required=True)
    parser.add_argument("--proton",type=Path,required=True)
    parser.add_argument("--existing",default="")
    args = parser.parse_args()
    try:
        report = exercise(args.payload,args.linux_bundle,args.proton,args.existing)
    except (OSError,ValueError,KeyError,configparser.Error,subprocess.SubprocessError) as error:
        report = {"passed":False,"error":str(error)}
    print(json.dumps(report,indent=2))
    return int(not report["passed"])


if __name__ == "__main__":
    sys.exit(main())

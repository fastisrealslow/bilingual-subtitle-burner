"""Audit the existing production timers. Only --apply may disable them.

Run with the production deployment credentials, while deployment and trigger
repair workflows are paused. No FC invocation or function code update is needed.
"""
import argparse
import json
import os

REPOSITORY = "fastisrealslow/bilingual-subtitle-burner"
REGION = "cn-hangzhou"
FUNCTION = "fc-develop"
# Keep the allowlist independent of future rollout policy changes.
TIMERS = {
    "dispatch": {"0 37 * * * *": {"triggerName": "dispatch"}},
    "experiment-observations": {
        "0 47 * * * *": {"triggerName": "experiment-observations",
                         "purpose": "read_only_experiment_statistics"},
    },
    "publish": {
        "0 55 13 * * *": {"triggerName": "publish-recovery",
                          "purpose": "last_chance_daily_four"},
        "0 0 2,6,8,13 * * *": {"triggerName": "publish"},
    },
}


class Refused(Exception):
    """Only fixed local reason codes may appear in the audit output."""


def check_target(env):
    if env.get("GITHUB_REPOSITORY") != REPOSITORY:
        raise Refused("repository_mismatch")
    if env.get("FC_REGION", REGION) != REGION or env.get("FC_FUNCTION_NAME", FUNCTION) != FUNCTION:
        raise Refused("target_mismatch")


def unique_object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise Refused("duplicate_json_field")
    return result


def config_for(trigger, name):
    if trigger.trigger_type != "timer" or trigger.qualifier != "LATEST":
        raise Refused("wrong_type_or_version:" + name)
    try:
        cfg = json.loads(trigger.trigger_config, object_pairs_hook=unique_object)
        expected = TIMERS[name][cfg["cronExpression"]]
        payload = json.loads(cfg["payload"], object_pairs_hook=unique_object)
        if type(cfg["enable"]) is not bool or payload != expected:
            raise Refused("unverified_config:" + name)
        json.dumps(cfg, allow_nan=False)
    except (KeyError, TypeError, ValueError):
        raise Refused("invalid_config:" + name) from None
    return cfg


def snapshot(client, models, runtime):
    function = client.get_function_with_options(
        FUNCTION, models.GetFunctionRequest(qualifier="LATEST"), {}, runtime).body
    if (function.function_name != FUNCTION or not function.function_id
            or function.handler != "index.handler"
            or not (function.runtime or "").startswith("python3")
            or not {"GITHUB_TOKEN", "BILIBILI_COOKIES"}.issubset(function.environment_variables or {})):
        raise Refused("unverified_function")
    ids = {}
    configs = {}
    seen = set()
    cursor = None
    for _ in range(100):
        page = client.list_triggers_with_options(
            FUNCTION, models.ListTriggersRequest(limit=100, next_token=cursor), {}, runtime).body
        for trigger in page.triggers or []:
            name = trigger.trigger_name
            if name not in TIMERS:
                continue
            if name in configs or not trigger.trigger_id or trigger.trigger_id in ids.values():
                raise Refused("ambiguous_trigger:" + name)
            configs[name] = config_for(trigger, name)
            ids[name] = trigger.trigger_id
        cursor = page.next_token
        if not cursor:
            break
        if not isinstance(cursor, str) or cursor in seen:
            raise Refused("invalid_pagination")
        seen.add(cursor)
    else:
        raise Refused("incomplete_inventory")
    if configs.keys() != TIMERS.keys():
        raise Refused("missing_timer:" + ",".join(sorted(TIMERS.keys() - configs.keys())))
    return (function.function_id, ids), configs


def run(client, models, runtime, *, apply=False):
    identity, configs = snapshot(client, models, runtime)
    before = {name: configs[name]["enable"] for name in TIMERS}
    if apply:
        for name in TIMERS:
            if not before[name]:
                continue
            # A previous successful update is never rolled back by enabling a timer.
            # Read the entire set again immediately before each mutation.
            if snapshot(client, models, runtime) != (identity, configs):
                raise Refused("state_changed_before_update")
            configs[name] = dict(configs[name], enable=False)
            body = models.UpdateTriggerInput(trigger_config=json.dumps(configs[name], allow_nan=False))
            client.update_trigger_with_options(
                FUNCTION, name, models.UpdateTriggerRequest(body=body), {}, runtime)
            if snapshot(client, models, runtime) != (identity, configs):
                raise Refused("readback_mismatch:" + name)
    return {"ok": True, "mode": "apply" if apply else "audit",
            "enabled_before": before,
            "enabled_after": {name: configs[name]["enable"] for name in TIMERS}}


def connect():
    from alibabacloud_fc20230330 import models
    from alibabacloud_fc20230330.client import Client
    from alibabacloud_tea_openapi.models import Config
    from alibabacloud_tea_util.models import RuntimeOptions

    client = Client(Config(access_key_id=os.environ["ALIYUN_AK"],
                           access_key_secret=os.environ["ALIYUN_SK"],
                           endpoint=f"fcv3.{REGION}.aliyuncs.com"))
    return client, models, RuntimeOptions(connect_timeout=10000, read_timeout=60000, autoretry=False)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args(argv)
    try:
        check_target(os.environ)
        report = run(*connect(), apply=args.apply)
    except Refused as exc:
        report = {"ok": False, "reason": str(exc)}
    except Exception:
        # SDK errors can include signed request headers and raw response bodies.
        report = {"ok": False, "reason": "sdk_or_configuration_failure"}
    print(json.dumps(report, sort_keys=True))
    return 0 if report["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
